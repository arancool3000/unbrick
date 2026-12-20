#!/usr/bin/env python3
"""Build real, broken browser profiles for the tests (no personal data: made-up sites only).

    python3 make_samples.py HOME [--clean]

HOME gets:
  Chrome  "Default":   hijacked search (unknown site) + home page on a search-redirect site
  Chrome  "Profile 1": damaged Preferences (cut off half way) + an extension that takes over search
  Edge    "Default":   clean (must be left alone)
  Firefox "x.default-release": user.js forcing a hijacked home page, a hijacked search engine in
                       search.json.mozlz4, Firefox proxy pointing at a dead port, an add-on (.xpi) overriding search
  Firefox "y.clean":   clean
Each has Bookmarks / Login Data / History (or places.sqlite / logins.json) that must stay put.
"""
import os, sys, json, zipfile, sqlite3, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from browsers import write_mozlz4   # noqa: E402


def w(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(data)


def keepers_chromium(p):
    w(os.path.join(p, "Bookmarks"), json.dumps({"roots": {"bookmark_bar": {"children": [{"name": "Example", "url": "https://example.org/"}]}}}))
    w(os.path.join(p, "Login Data"), "SQLite format 3\0fake", "w")
    w(os.path.join(p, "History"), "SQLite format 3\0fake", "w")
    os.makedirs(os.path.join(p, "Cache", "Cache_Data"), exist_ok=True)
    w(os.path.join(p, "Cache", "Cache_Data", "data_0"), "x" * 1000)


def webdata(p, url):
    con = sqlite3.connect(os.path.join(p, "Web Data"))
    con.execute("create table meta(key longvarchar not null unique primary key, value longvarchar)")
    con.execute("create table keywords(id integer primary key, short_name varchar, keyword varchar, url varchar)")
    con.execute("insert into keywords values(7,'Search','s',?)", (url,))
    con.execute("insert into meta values('Default Search Provider ID','7')")
    con.commit(); con.close()


def main(home, clean=False):
    if clean and os.path.isdir(home):
        shutil.rmtree(home)
    cfg = {"darwin": ("Library/Application Support/Google/Chrome", "Library/Application Support/Microsoft Edge",
                      "Library/Application Support/Firefox"),
           "linux": (".config/google-chrome", ".config/microsoft-edge", ".mozilla/firefox"),
           "win32": ("AppData/Local/Google/Chrome/User Data", "AppData/Local/Microsoft/Edge/User Data",
                     "AppData/Roaming/Mozilla/Firefox")}[sys.platform if sys.platform in ("darwin", "win32") else "linux"]
    chrome, edge, fx = (os.path.join(home, c) for c in cfg)

    d = os.path.join(chrome, "Default")
    keepers_chromium(d)
    w(os.path.join(d, "Preferences"), json.dumps({
        "homepage": "http://search.hijack-sample.test/home", "homepage_is_newtabpage": False,
        "session": {"restore_on_startup": 4, "startup_urls": ["http://search.hijack-sample.test/"]},
        "default_search_provider_data": {"template_url_data": {"url": "http://search.hijack-sample.test/q?s={searchTerms}"}}}))
    w(os.path.join(d, "Secure Preferences"), json.dumps({"protection": {"macs": {}}}))
    webdata(d, "http://search.hijack-sample.test/q?s={searchTerms}")

    p1 = os.path.join(chrome, "Profile 1")
    keepers_chromium(p1)
    w(os.path.join(p1, "Preferences"), '{"homepage": "https://www.example.org/", "session": {"restore_on')   # cut off
    w(os.path.join(p1, "Secure Preferences"), json.dumps({"extensions": {"settings": {}}}))
    ext = os.path.join(p1, "Extensions", "abcdefghijklmnopabcdefghijklmnop", "1.0.0_0")
    w(os.path.join(ext, "manifest.json"), json.dumps({
        "name": "__MSG_appName__", "default_locale": "en", "manifest_version": 3, "version": "1.0.0",
        "chrome_settings_overrides": {"search_provider": {"name": "Sample", "keyword": "s", "is_default": True,
                                                          "search_url": "https://__MSG_host__/search?q={searchTerms}",
                                                          "encoding": "UTF-8", "favicon_url": "https://x.test/f.ico"}}}))
    w(os.path.join(ext, "_locales", "en", "messages.json"), json.dumps({"appName": {"message": "Super Search Tab"},
                                                                         "host": {"message": "feed.sample-hijack.test"}}))
    w(os.path.join(chrome, "Local State"), json.dumps({"profile": {"info_cache": {}}}))

    e = os.path.join(edge, "Default")
    keepers_chromium(e)
    w(os.path.join(e, "Preferences"), json.dumps({"homepage": "https://www.bbc.co.uk/", "homepage_is_newtabpage": False,
                                                   "default_search_provider_data": {"template_url_data": {"url": "https://www.bing.com/search?q={searchTerms}"}}}))

    os.makedirs(fx, exist_ok=True)
    w(os.path.join(fx, "profiles.ini"), "[General]\nStartWithLastProfile=1\nVersion=2\n\n"
      "[Profile0]\nName=default-release\nIsRelative=1\nPath=x1y2z3.default-release\nDefault=1\n\n"
      "[Profile1]\nName=clean\nIsRelative=1\nPath=a9b8c7.clean\n")
    f = os.path.join(fx, "x1y2z3.default-release")
    w(os.path.join(f, "places.sqlite"), "SQLite format 3\0fake")
    w(os.path.join(f, "logins.json"), json.dumps({"logins": []}))
    w(os.path.join(f, "key4.db"), "SQLite format 3\0fake")
    w(os.path.join(f, "prefs.js"), '// Mozilla User Preferences\n'
      'user_pref("browser.startup.homepage", "http://www.find-it-fast.test/?src=hp");\n'
      'user_pref("network.proxy.type", 1);\nuser_pref("network.proxy.http", "127.0.0.1");\n'
      'user_pref("network.proxy.http_port", 3999);\n')
    w(os.path.join(f, "user.js"), 'user_pref("browser.startup.homepage", "http://www.find-it-fast.test/?src=hp");\n')
    write_mozlz4(os.path.join(f, "search.json.mozlz4"), {
        "version": 9, "metaData": {"defaultEngineId": "e1", "useSavedOrder": False},
        "engines": [{"id": "g", "_name": "Google", "_isAppProvided": True, "_loadPath": "[app]google@search.mozilla.org"},
                    {"id": "e1", "_name": "Fast Find", "_loadPath": "[addon]fastfind@sample",
                     "_urls": [{"template": "https://www.find-it-fast.test/s?q={searchTerms}&affid=77"}]}]})
    w(os.path.join(f, "extensions.json"), json.dumps({"schemaVersion": 36, "addons": []}))
    os.makedirs(os.path.join(f, "extensions"), exist_ok=True)
    with zipfile.ZipFile(os.path.join(f, "extensions", "fastfind@sample.xpi"), "w") as z:
        z.writestr("manifest.json", json.dumps({"name": "Fast Find", "manifest_version": 2, "version": "1",
                                                "chrome_settings_overrides": {"search_provider": {
                                                    "name": "Fast Find", "search_url": "https://www.find-it-fast.test/s?q={searchTerms}",
                                                    "is_default": True}}}))
    c = os.path.join(fx, "a9b8c7.clean")
    w(os.path.join(c, "places.sqlite"), "SQLite format 3\0fake")
    w(os.path.join(c, "prefs.js"), 'user_pref("browser.startup.homepage", "https://www.wikipedia.org/");\n')
    write_mozlz4(os.path.join(c, "search.json.mozlz4"), {"version": 9, "metaData": {"defaultEngineId": "g"},
                                                       "engines": [{"id": "g", "_name": "Google", "_isAppProvided": True}]})


if __name__ == "__main__":
    main(sys.argv[1], "--clean" in sys.argv)
