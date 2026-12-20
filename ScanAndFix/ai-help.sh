#!/bin/bash
# AI repair helper (Mac, Linux, Raspberry Pi).   bash ai-help.sh [report.txt]
# Order of preference:
#   1. an AI agent already installed on this computer (Claude Code `claude`, OpenAI Codex `codex`)
#   2. a Claude or ChatGPT desktop app (opens it, report copied to the clipboard)
#   3. an API key (Claude: full repair agent that asks before every command; ChatGPT: advice only)
# API keys: typed when asked (safest), or ANTHROPIC_API_KEY / OPENAI_API_KEY, or the stick's ai-keys.conf.
STICK="$(cd "$(dirname "$0")/.." && pwd)"
REPORT="${1:-$(ls -t "$STICK"/Reports/*.txt 2>/dev/null | head -1)}"
[ -f "$REPORT" ] || { echo "No scan report yet. Run the Scan and Fix tool first."; exit 1; }
LOG="${REPORT%.txt}-ai.txt"
OS="$(uname -s) $(uname -r) $(uname -m)"
TASK="You are repairing this computer ($OS). Below is a scan report from a USB repair stick. Explain what is wrong in plain English, then fix it. Prefer safe, reversible fixes, back up anything before changing it, and never delete user data. Ask before anything risky.

$(cat "$REPORT")"
PAST=$(bash "$STICK/ScanAndFix/learn.sh" recall "$REPORT")
if [ -n "$PAST" ]; then
  echo "This stick has fixed similar problems before. Using what it learned."
  TASK="$TASK

What this repair stick learned from earlier repairs with similar problems (try what worked first, don't repeat what failed, still check it fits this computer):
$PAST"
fi
# after any AI session: ask whether it worked, and remember the answer for next time
learn_after() {
  read -r -p "Is the problem fixed now? [y = yes / p = partly / n = no] " r </dev/tty
  case $r in [yY]*) r=yes;; [pP]*) r=partly;; *) r=no;; esac
  bash "$STICK/ScanAndFix/learn.sh" record "$REPORT" "$LOG" "$r"
}
trap learn_after EXIT

# 1. installed agent CLIs
for cli in claude codex; do
  if command -v $cli >/dev/null; then
    read -r -p "Found the $cli agent on this computer. Ask it to repair the computer? [Y/n] " a
    if [[ ! $a =~ ^[nN] ]]; then $cli "$TASK"; exit $?; fi
  fi
done

# 2. desktop apps
copy() { (command -v pbcopy >/dev/null && pbcopy) || (command -v xclip >/dev/null && xclip -sel clip) || (command -v wl-copy >/dev/null && wl-copy) || cat >/dev/null; }
for app in "Claude" "ChatGPT"; do
  lc=$(echo "$app" | tr A-Z a-z)
  if [ -d "/Applications/$app.app" ] || [ -d "$HOME/Applications/$app.app" ] || command -v "$lc-desktop" >/dev/null 2>&1; then
    read -r -p "Found the $app app. Open it with the scan report copied, ready to paste? [Y/n] " a
    if [[ ! $a =~ ^[nN] ]]; then
      printf '%s' "$TASK" | copy
      open -a "$app" 2>/dev/null || "$lc-desktop" >/dev/null 2>&1 &
      echo "The report is on the clipboard. Paste it into $app (Cmd/Ctrl+V) and follow its steps."; exit 0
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

if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  # Claude repair agent: Claude proposes one shell command at a time; you approve each one.
  TOOLS='[{"name":"run_command","description":"Run one shell command on the computer being repaired and return its output. The person at the keyboard approves every command before it runs.","input_schema":{"type":"object","properties":{"command":{"type":"string","description":"The shell command to run"},"why":{"type":"string","description":"One plain-English sentence on what this does and why"}},"required":["command","why"],"additionalProperties":false},"strict":true}]'
  MSGS=$(jq -n --arg t "$TASK" '[{"role":"user","content":$t}]')
  for turn in $(seq 1 40); do
    BODY=$(jq -n --argjson m "$MSGS" --argjson tools "$TOOLS" \
      '{model:"claude-opus-5-5",max_tokens:16000,thinking:{type:"adaptive"},output_config:{effort:"high"},fallbacks:"default",tools:$tools,messages:$m}')
    RESP=$(curl -s https://api.anthropic.com/v1/messages -H "content-type: application/json" \
      -H "x-api-key: $ANTHROPIC_API_KEY" -H "anthropic-version: 2026-10-21" \
      -H "anthropic-beta: server-side-fallback-2026-07-01" -d "$BODY")
    if [ "$(echo "$RESP" | jq -r '.type')" = error ]; then echo "Claude API error: $(echo "$RESP" | jq -r '.error.message')"; exit 1; fi
    STOP=$(echo "$RESP" | jq -r '.stop_reason')
    echo "$RESP" | jq -r '.content[] | select(.type=="text") | .text' | tee -a "$LOG"
    [ "$STOP" = refusal ] && { echo "Claude declined this request."; exit 1; }
    MSGS=$(jq -n --argjson m "$MSGS" --argjson c "$(echo "$RESP" | jq '.content')" '$m + [{role:"assistant",content:$c}]')
    [ "$STOP" = tool_use ] || break
    RESULTS='[]'
    while IFS= read -r call; do
      id=$(echo "$call" | jq -r .id); cmd=$(echo "$call" | jq -r .input.command); why=$(echo "$call" | jq -r .input.why)
      printf '\n  Claude wants to run:  %s\n  Why: %s\n' "$cmd" "$why"
      read -r -p "  Run it? [y/N] " a </dev/tty
      if [[ $a =~ ^[yY] ]]; then out=$(bash -c "$cmd" 2>&1 | tail -c 20000); err=false; echo "\$ $cmd" >> "$LOG"; echo "$out" | tee -a "$LOG"
      else out="The person declined to run this command."; err=true; fi
      RESULTS=$(jq -n --argjson r "$RESULTS" --arg id "$id" --arg o "$out" --argjson e $err '$r + [{type:"tool_result",tool_use_id:$id,content:$o,is_error:$e}]')
    done < <(echo "$RESP" | jq -c '.content[] | select(.type=="tool_use")')
    MSGS=$(jq -n --argjson m "$MSGS" --argjson r "$RESULTS" '$m + [{role:"user",content:$r}]')
  done
  echo; echo "Saved to $LOG"
elif [ -n "${OPENAI_API_KEY:-}" ]; then
  # ChatGPT: written advice only (no commands are run).
  BODY=$(jq -n --arg t "$TASK" '{model:"gpt-5",input:$t}')
  curl -s https://api.openai.com/v1/responses -H "content-type: application/json" -H "authorization: Bearer $OPENAI_API_KEY" -d "$BODY" \
    | jq -r '.output[]? | select(.type=="message") | .content[]?.text // empty, (.error.message? // empty)' | tee -a "$LOG"
else
  echo "No AI available. Open the report and the Guide folder for manual steps: $REPORT"
fi
