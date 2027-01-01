#!/usr/bin/env python3
"""Recreate exclusively synthetic fixtures in a new directory."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from test_cli import make

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',nargs='?',default='synthetic_fixtures');args=p.parse_args()
    root=Path(args.directory);root.mkdir(parents=True,exist_ok=False)
    make(root/'short_sdr.mp4')
    make(root/'horizontal_hlg.mp4',size='288x160',color='hlg')
    make(root/'horizontal_pq.mp4',size='288x160',color='pq')
    make(root/'silent.mp4',audio='anullsrc=r=48000:cl=mono',duration=3)
    print(f'Created synthetic fixtures in {root}')
if __name__=='__main__':main()
