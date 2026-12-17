"""Apply an already reviewed manifest through the guarded HM migration API."""
import argparse
import json
import os
import sys
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', nargs='?', help='JSON containing rows and migration_id')
    parser.add_argument('--url',default=os.environ.get('HEARTH_MEMORY_URL',''))
    parser.add_argument('--apply',action='store_true',help='Apply reviewed metadata changes; default is read-only preview')
    parser.add_argument('--rollback',metavar='MIGRATION_ID')
    args=parser.parse_args()
    token=os.environ.get('HEARTH_MEMORY_ADMIN_TOKEN','')
    if not args.url or not token:
        parser.error('HEARTH_MEMORY_URL and HEARTH_MEMORY_ADMIN_TOKEN are required')
    if args.rollback:
        if args.apply or args.manifest:
            parser.error('rollback is separate from applying a manifest')
        operation='rollback'; payload={'migration_id':args.rollback}
    else:
        if not args.manifest:
            parser.error('reviewed manifest required')
        with open(args.manifest,encoding='utf-8') as file:
            payload=json.load(file)
        operation='apply' if args.apply else 'preview'
    request=Request(args.url.rstrip('/')+'/api/categories/migration/'+operation,
                    data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    try:
        with urlopen(request,timeout=120) as response:
            report=json.load(response)
        print(json.dumps(report,indent=2))
        return 2 if report.get('conflicts') else 0
    except HTTPError as error:
        # No headers, credentials or request contents appear in errors.
        print(f'HM migration request failed with HTTP {error.code}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
