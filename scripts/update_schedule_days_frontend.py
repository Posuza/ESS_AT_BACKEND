"""Keep generated shift_sequence in the existing roster calendar (no UI redesign)."""
from pathlib import Path
import argparse
import shutil
from datetime import datetime


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--apply',action='store_true')
    p.add_argument('--file',type=Path,default=Path('../frontend/src/pages/HR/Management/Schedules/Schedule/SingleSchedulePage.tsx'))
    a=p.parse_args(); path=a.file.resolve()
    source=path.read_text(encoding='utf-8')
    old_type='api.post<{items:Day[];design_version:number}>'
    new_type='api.post<{items:(Day & {shift_sequence?:number})[];design_version:number}>'
    old_map='r.items.map(i=>({...emptyLoc,...i,shift_sequence:1}))'
    new_map='r.items.map(i=>({...emptyLoc,...i,shift_sequence:i.shift_sequence??1}))'
    if source.count(new_type)==source.count(new_map)==1:
        print('Already updated:',path); return
    if source.count(old_type)!=1 or source.count(old_map)!=1:
        raise SystemExit('Source has changed; no file written. Preserve generated shift_sequence manually in the /generate handler.')
    print('Frontend:',path,'\nPreserve the generated shift sequence instead of replacing it with 1.')
    if a.apply:
        backup=Path('../backups')/('schedule_day_frontend_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        backup.mkdir(parents=True,exist_ok=False); shutil.copy2(path,backup/path.name)
        path.write_text(source.replace(old_type,new_type).replace(old_map,new_map),encoding='utf-8')
        print('Applied. Backup:',backup.resolve())
    else: print('Preview only.')

if __name__=='__main__': main()
