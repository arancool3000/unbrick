#!/bin/bash
# AI repair helper (Mac, Linux, Raspberry Pi).   bash ai-help.sh [report.txt]
# Order of preference:
#   1. an AI agent already installed on this computer (Claude Code `claude`, OpenAI Codex `codex`)
#   2. a Claude or ChatGPT desktop app (opens it, report copied to the clipboard)
#   3. an API key (Claude: full repair agent that asks before every command; ChatGPT: advice only)
# API keys: typed when asked (safest), or ANTHROPIC_API_KEY / OPENAI_API_KEY, or the stick's ai-keys.conf.
STICK="$(cd "$(dirname "$0")/.." && pwd)"
# newest scan report: not an earlier AI session (-ai.txt) or another tool's log
REPORT="${1:-$(ls -t "$STICK"/Reports/*.txt 2>/dev/null | grep -v -e '-ai\.txt$' | while IFS= read -r f; do head -c 4096 "$f" | grep -q "=== Scan & Fix" && { printf '%s\n' "$f"; break; }; done)}"
[ -f "$REPORT" ] || { echo "No scan report yet. Run the Scan and Fix tool first."; exit 1; }
LOG="${REPORT%.txt}-ai.txt"
OS="$(uname -s) $(uname -r) $(uname -m)"
W=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-ai.XXXXXX") || { echo "This computer has no room for a temporary file. Free some space and try again."; exit 1; }
trap 'rm -rf "$W"' EXIT
# a flooded report (100,000 lines) would be refused as too long, and cost a fortune: send its start, its problem lines and its end
short_report() {
  if [ "$(wc -c < "$SAFE")" -le 60000 ]; then cat "$SAFE"; return; fi
  head -c 15000 "$SAFE"; printf '\n(... the report is very long: only its first different problem lines and its end follow ...)\n'
  grep -E "FOUND|ALERT|WARNING|FIXED" "$SAFE" | cut -c1-300 | awk '!seen[$0]++ && n++ < 100' | head -c 20000
  printf '\n(... the end of the report ...)\n'; tail -c 15000 "$SAFE"
}
# Only a cleaned copy ever goes to an AI: the report, and what the stick learned (its commands can hold names or a Wi-Fi
# password) are cleaned together by ai-safe-report.sh. If that fails, nothing is sent.
echo "Taking your personal details out of the report first..."
IN="$W/$(basename "$REPORT")"; cat "$REPORT" > "$IN" || { echo "The report could not be read, so nothing was sent."; exit 1; }
PAST=$(bash "$STICK/ScanAndFix/learn.sh" recall "$REPORT")
if [ -n "$PAST" ]; then
  echo "This stick has fixed similar problems before. Using what it learned."
  printf '\n%s\n%s\n' "What this repair stick learned from earlier repairs with similar problems (try what worked first, don't repeat what failed, still check it fits this computer):" "$PAST" >> "$IN"
fi
SAFE=$(bash "$STICK/ScanAndFix/ai-safe-report.sh" "$IN") && [ -s "$SAFE" ] || { echo "Your personal details could not be taken out of the report, so nothing was sent to an AI."; exit 1; }
echo "Only that copy is sent, not the report itself. You can open it now and read it before you go on."
TASK="You are repairing this computer ($OS). Below is a scan report from a USB repair stick. Explain what is wrong in plain English, then fix it. Prefer safe, reversible fixes, back up anything before changing it, and never delete user data. Ask before anything risky. To protect the person's privacy, names, addresses, serial numbers and keys in the report were replaced with labels such as [USER], [COMPUTER] or [file]: they are not part of the fault. Look up a real path on the computer when a command needs one, and don't ask for the person's name or other private details.

$(short_report)"
# after any AI session: ask whether it worked, and remember the answer for next time
ASKED=""
learn_after() {
  rm -rf "$W"
  [ -n "$ASKED" ] || return        # no AI was used: there is nothing to remember
  { : </dev/tty; } 2>/dev/null || return                    # nobody there to ask, and no answer is not a "no"
  read -r -p "Is the problem fixed now? [y = yes / p = partly / n = no] " r </dev/tty || return
  case $r in [yY]*) r=yes;; [pP]*) r=partly;; *) r=no;; esac
  bash "$STICK/ScanAndFix/learn.sh" record "$REPORT" "$LOG" "$r"
}
trap learn_after EXIT

# 1. installed agent CLIs
for cli in claude codex; do
  if command -v $cli >/dev/null; then
    read -r -p "Found the $cli agent on this computer. Ask it to repair the computer? It can look at files here while it works. [Y/n] " a
    if [[ ! $a =~ ^[nN] ]]; then ASKED=1; $cli "$TASK"; exit $?; fi
  fi
done

# 2. desktop apps
copy() { for c in pbcopy wl-copy "xclip -sel clip"; do command -v ${c%% *} >/dev/null && $c < "$W/task" >/dev/null 2>&1 && return; done; return 1; }
for app in "Claude" "ChatGPT"; do
  lc=$(echo "$app" | tr A-Z a-z)
  if [ -d "/Applications/$app.app" ] || [ -d "${UNBRICK_HOME:-$HOME}/Applications/$app.app" ] || command -v "$lc-desktop" >/dev/null 2>&1; then
    read -r -p "Found the $app app. Open it with the scan report copied, ready to paste? [Y/n] " a
    if [[ ! $a =~ ^[nN] ]]; then
      ASKED=1; printf '%s' "$TASK" > "$W/task"; COPIED=""; copy && COPIED=1
      open -a "$app" 2>/dev/null || "$lc-desktop" >/dev/null 2>&1 &
      if [ -n "$COPIED" ]; then echo "The report is on the clipboard. Paste it into $app (Cmd/Ctrl+V) and follow its steps."
      else echo "The report could not be copied. Add this file to a new chat in $app instead: $SAFE"; fi
      exit 0
    fi
  fi
done

# 3. API keys
[ -f "$STICK/ai-keys.conf" ] && . "$STICK/ai-keys.conf"
command -v jq >/dev/null || { echo "The API helper needs jq (Mac: brew install jq; Linux: apt install jq)."; exit 1; }
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "No AI app or agent found. Paste an API key to use one (it is not saved):"
  read -r -s -p "  Claude API key (sk-ant-..., Enter to skip): " ANTHROPIC_API_KEY; echo
  [ -z "$ANTHROPIC_API_KEY" ] && { read -r -s -p "  OpenAI API key (sk-..., Enter to skip): " OPENAI_API_KEY; echo; }
fi

# The conversation is kept in files: a program's arguments are limited to 128 KB each, and other people on this
# computer can see them, so neither the report nor the key is ever passed that way.
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  # Claude repair agent: Claude proposes one shell command at a time; you approve each one.
  TOOLS='[{"name":"run_command","description":"Run one shell command on the computer being repaired and return its output. The person at the keyboard approves every command before it runs.","input_schema":{"type":"object","properties":{"command":{"type":"string","description":"The shell command to run"},"why":{"type":"string","description":"One plain-English sentence on what this does and why"}},"required":["command","why"],"additionalProperties":false},"strict":true}]'
  printf 'header = "x-api-key: %s"\n' "$ANTHROPIC_API_KEY" > "$W/key"
  printf '%s' "$TASK" | jq -R -s '[{"role":"user","content":.}]' > "$W/msgs"
  echo "Nothing runs unless you say yes. What a command prints goes to Claude as it is, so say no to any that would show something private."
  for turn in $(seq 1 40); do
    echo; echo "Claude is thinking. This can take a few minutes..."
    jq -n --slurpfile m "$W/msgs" --argjson tools "$TOOLS" \
      '{model:"claude-opus-5-5",max_tokens:16000,thinking:{type:"adaptive"},output_config:{effort:"high"},fallbacks:"default",tools:$tools,messages:$m[0]}' > "$W/body"
    curl -s --connect-timeout 20 --max-time 900 -K "$W/key" https://api.anthropic.com/v1/messages -H "content-type: application/json" \
      -H "anthropic-version: 2026-10-21" \
      -H "anthropic-beta: server-side-fallback-2026-07-01" --data-binary "@$W/body" > "$W/resp"
    if ! jq -e .type "$W/resp" >/dev/null 2>&1; then echo "Couldn't reach Claude. Check the internet connection and try again."; exit 1; fi
    if [ "$(jq -r .type "$W/resp")" = error ]; then echo "Claude API error: $(jq -r .error.message "$W/resp")"; exit 1; fi
    ASKED=1; STOP=$(jq -r .stop_reason "$W/resp")
    jq -r '.content[] | select(.type=="text") | .text' "$W/resp" | tee -a "$LOG"
    [ "$STOP" = refusal ] && { echo "Claude declined this request."; exit 1; }
    jq -n --slurpfile m "$W/msgs" --slurpfile r "$W/resp" '$m[0] + [{role:"assistant",content:$r[0].content}]' > "$W/new" && mv "$W/new" "$W/msgs"
    [ "$STOP" = tool_use ] || break
    echo '[]' > "$W/results"
    while IFS= read -r call; do
      id=$(echo "$call" | jq -r .id); cmd=$(echo "$call" | jq -r .input.command); why=$(echo "$call" | jq -r .input.why)
      printf '\n  Claude wants to run:  %s\n  Why: %s\n' "$cmd" "$why"
      read -r -p "  Run it? [y/N] " a </dev/tty
      if [[ $a =~ ^[yY] ]]; then out=$(bash -c "$cmd" 2>&1 | tail -c 20000); err=false; echo "\$ $cmd" >> "$LOG"; echo "$out" | tee -a "$LOG"
      else out="The person declined to run this command."; err=true; fi
      printf '%s' "$out" | jq -R -s --slurpfile r "$W/results" --arg id "$id" --argjson e $err '. as $o | $r[0] + [{type:"tool_result",tool_use_id:$id,content:$o,is_error:$e}]' > "$W/new" && mv "$W/new" "$W/results"
    done < <(jq -c '.content[] | select(.type=="tool_use")' "$W/resp")
    jq -n --slurpfile m "$W/msgs" --slurpfile r "$W/results" '$m[0] + [{role:"user",content:$r[0]}]' > "$W/new" && mv "$W/new" "$W/msgs"
  done
  echo; echo "Saved to $LOG"
elif [ -n "${OPENAI_API_KEY:-}" ]; then
  # ChatGPT: written advice only (no commands are run).
  printf 'header = "authorization: Bearer %s"\n' "$OPENAI_API_KEY" > "$W/key"
  printf '%s' "$TASK" | jq -R -s '{model:"gpt-5",input:.}' > "$W/body"
  echo "Asking ChatGPT. This can take a few minutes..."
  curl -s --connect-timeout 20 --max-time 900 -K "$W/key" https://api.openai.com/v1/responses -H "content-type: application/json" --data-binary "@$W/body" > "$W/resp"
  if ! jq -e . "$W/resp" >/dev/null 2>&1; then echo "Couldn't reach ChatGPT. Check the internet connection and try again."; exit 1; fi
  if jq -e .error.message "$W/resp" >/dev/null 2>&1; then echo "ChatGPT error: $(jq -r .error.message "$W/resp")"; exit 1; fi
  ASKED=1; jq -r '.output[]? | select(.type=="message") | .content[]?.text // empty' "$W/resp" | tee -a "$LOG"
else
  echo "No AI available. Open the report and the Guide folder for manual steps: $REPORT"
fi
