#!/bin/bash
# Makes real camera-style sample files (good and broken) with ffmpeg, for the gadgets tests.
# Usage: make-media.sh OUTDIR     (run on any computer with ffmpeg; the VM test copies OUTDIR onto card images)
set -e
OUT="${1:?output folder}"; mkdir -p "$OUT"; cd "$OUT"
ff() { ffmpeg -loglevel error -y "$@"; }
ff -f lavfi -i testsrc=size=640x360:rate=30 -f lavfi -i sine=frequency=440 -t 3 -c:v libx264 -pix_fmt yuv420p -c:a aac good.mp4
ff -f lavfi -i testsrc=size=160x90:rate=30 -t 3 -c:v libx264 -pix_fmt yuv420p low.mp4
ff -f lavfi -i testsrc=size=320x240:rate=25 -t 3 -c:v mpeg4 good.avi
ff -f lavfi -i testsrc=size=320x240:rate=25 -t 3 -c:v libx264 -f mpegts good.ts
ff -f lavfi -i testsrc=size=320x240 -frames:v 1 good.jpg
cut_to() { python3 -c "import sys,os;p,q,f=sys.argv[1],sys.argv[2],float(sys.argv[3]);d=open(p,'rb').read();open(q,'wb').write(d[:int(len(d)*f)])" "$@"; }
cut_to good.mp4 cut.mp4 0.6          # recording cut off: no moov index
cut_to good.avi cut.avi 0.5
python3 - <<'PY'
d=open('good.ts','rb').read(); open('cut.ts','wb').write(d[:len(d)//188*188-50])
d=open('good.jpg','rb').read(); open('cut.jpg','wb').write(d[:len(d)//2])
d=bytearray(open('good.mp4','rb').read()); i=d.find(b'moov')-4; d[i:]=b'\0'*(len(d)-i); open('zerotail.mp4','wb').write(bytes(d))
PY
: > empty.mp4
ls -la
