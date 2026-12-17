"""Test metadata preservation and rollback on an isolated copy of an export."""
import hashlib
import json
import os
import sys
import tempfile
os.environ['HEARTH_DATA_DIR']=tempfile.mkdtemp(prefix='hm-migration-validation-')
os.environ['HEARTH_MEMORY_ADMIN_TOKEN']=''
sys.path.insert(0,'/app')
import app

records=[json.loads(line) for line in open('/snapshot.jsonl',encoding='utf-8') if line.strip()]
manifest=json.load(open('/src/scripts/reviewed-cc-manifest.json',encoding='utf-8'))
for start in range(0,len(records),100):
    batch=records[start:start+100]
    app.drawers.add(ids=[r['drawer_id'] for r in batch],documents=[r['content'] for r in batch],
        metadatas=[{k:v for k,v in r.items() if k not in {'drawer_id','content'}} for r in batch],
        embeddings=[[1.0]+[0.0]*383]*len(batch))
service=app._migration_service()
before={r['drawer_id']:r for r in records}
preview=service.preview(manifest['rows'])
assert preview['ready']==len(manifest['rows']) and preview['conflicts']==0,preview
report=service.apply(manifest['migration_id'],manifest['rows'],'snapshot-test')
assert report['applied']==len(manifest['rows']) and report['conflicts']==0,report
changed={r['drawer_id'] for r in manifest['rows']}
got=app.drawers.get(include=['documents','metadatas'])
assert len(got['ids'])==len(records)
for identifier,content,meta in zip(got['ids'],got['documents'],got['metadatas']):
    original=before[identifier]
    assert content==original['content'],identifier
    expected={k:v for k,v in original.items() if k not in {'drawer_id','content'}}
    if identifier in changed:
        expected['category']='climate_central'
    assert meta==expected,identifier
assert app.status()['categories']['climate_central']==len(changed)
rollback=service.rollback(manifest['migration_id'],'snapshot-test')
assert rollback['rolled_back']==len(changed) and rollback['conflicts']==0
got=app.drawers.get(include=['documents','metadatas'])
for identifier,content,meta in zip(got['ids'],got['documents'],got['metadatas']):
    assert {'drawer_id':identifier,'content':content,**meta}==before[identifier],identifier
print(json.dumps({'snapshot_records':len(records),'assigned_and_rolled_back':len(changed),'content_and_all_metadata_preserved':True,
                  'embedding_note':'Synthetic embeddings used in isolated snapshot; migration updates metadata only.'},indent=2))
