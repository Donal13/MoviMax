#!/usr/bin/env python3
"""
MoviMax - cut the boring parts out of videos, join clips, add a soundtrack.

Install: pip install -r requirements.txt
Run:     python3 video_editor.py [videos or a .movimax project]
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from movimax.main import main

if __name__ == "__main__":
    main()
