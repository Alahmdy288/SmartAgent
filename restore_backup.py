"""Manual, explicit rollback of a SmartAgent text-file replacement.

Run python restore_backup.py --workspace <project> --list, then choose ID and
run --id <id> --apply. A changed current file is never overwritten.
"""
from __future__ import annotations
import argparse, hashlib, json, re
from pathlib import Path
from agent_tools import AgentTools
from security_paths import checked_path

def restore(workspace: Path, backup_id: str):
    if not re.fullmatch('[a-f0-9]{32}',backup_id): raise ValueError('Invalid backup ID')
    folder=checked_path(workspace,'.agent/backups',private=True)
    meta=checked_path(workspace,f'.agent/backups/{backup_id}.json',private=True)
    backup=checked_path(workspace,f'.agent/backups/{backup_id}.bak',private=True)
    content=json.loads(meta.read_text(encoding='utf8'))
    tools=AgentTools(workspace)
    args={'path':content['path'],'content':backup.read_bytes().decode('utf8')}
    preview=tools.prepare_write('write_file',args)
    if preview['before_sha256']!=content['after_sha256']:
        raise ValueError('File changed after this backup; refusing to overwrite newer edits.')
    return tools.execute('write_file',args,expected_write=preview)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace',type=Path,required=True)
    parser.add_argument('--list',action='store_true')
    parser.add_argument('--id')
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    try:
        folder=checked_path(args.workspace,'.agent/backups',private=True)
        if args.list and not args.apply:
            for entry in sorted(folder.glob('*.json')):
                if re.fullmatch('[a-f0-9]{32}',entry.stem):
                    safe=checked_path(args.workspace,f'.agent/backups/{entry.name}',private=True)
                    info=json.loads(safe.read_text(encoding='utf8'))
                    print(entry.stem, info.get('path','?'))
            return 0
        if not args.apply or not args.id: parser.error('--id and --apply required')
        print(restore(args.workspace,args.id));return 0
    except (ValueError,OSError,KeyError) as exc:
        print('Restore failed:',exc);return 1

if __name__=='__main__':raise SystemExit(main())
