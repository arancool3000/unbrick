#!/usr/bin/env python3
"""Fetch the free third-party Windows repair tools listed in thirdparty.json onto the stick ahead of time, so the
Windows boot menu (T) has them without internet.   python3 thirdparty-fetch.py [--to "<stick>/System files/Tools/3rdparty"]
Same as: thirdparty.py fetch all --os windows"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import thirdparty
if __name__ == "__main__": sys.exit(thirdparty.main(["fetch", "all", "--os", "windows"] + sys.argv[1:]))
