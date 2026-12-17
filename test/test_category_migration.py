import copy
import hashlib
import json
import unittest
from unittest.mock import patch
from test import test_memory_service as fixtures


class CategoryMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.MemoryServiceTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixtures.MemoryServiceTests.tearDownClass.__func__(cls)

    def setUp(self):
        self.assertTrue(callable(getattr(self.memory, "_migration_service", None)), "migration service missing")
        self.service = self.memory._migration_service()
        self.memory.drawers.delete(where={"wing":"migration-test"})
        self.original = {"wing":"migration-test", "room":"facts", "added_by":"original-author", "source":"Original source", "created_at":"2026-01-01T00:00:00+00:00", "record_class":"knowledge"}
        self.memory.drawers.add(ids=["drawer_migration_a", "drawer_migration_b"],
            documents=["Original content", "Second content"], metadatas=[self.original, self.original], embeddings=[[1.0]+[0.0]*383]*2)
        self.migration_id = "test_" + self.id().split('.')[-1]

    def rows(self):
        result=[]
        for identifier,content in (("drawer_migration_a","Original content"),("drawer_migration_b","Second content")):
            fingerprint=hashlib.sha256(json.dumps({"content":content,"metadata":self.original},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
            result.append({"drawer_id":identifier, "fingerprint":fingerprint, "previous_category":"", "category":"climate_central", "source":"Rad reviewed employer project evidence"})
        return result

    def detail(self, identifier="drawer_migration_a"):
        got=self.memory.drawers.get(ids=[identifier],include=["documents","metadatas"])
        return got["documents"][0], got["metadatas"][0]

    def test_metadata_only_preservation(self):
        rows=self.rows()
        self.assertEqual(self.service.preview(rows)["ready"],2)
        report=self.service.apply(self.migration_id,rows,"admin")
        self.assertEqual(report["applied"],2)
        doc,meta=self.detail()
        self.assertEqual(doc,"Original content")
        self.assertEqual({k:v for k,v in meta.items() if k!='category'},self.original)
        self.assertEqual(meta['category'],'climate_central')
        self.assertEqual(self.service.rollback(self.migration_id,"admin")["rolled_back"],2)
        self.assertEqual(self.detail()[1],self.original)
        self.assertEqual(self.service.rollback(self.migration_id,"admin")["rolled_back"],2)

    def test_partial_failure_resumes(self):
        update=self.memory.drawers.update
        def crash(**kwargs):
            update(**kwargs)
            raise RuntimeError("simulated process exit after committed update")
        with patch.object(self.memory.drawers,"update",crash):
            with self.assertRaises(RuntimeError):
                self.service.apply(self.migration_id,self.rows(),"admin")
        resumed=self.memory._migration_service().apply(self.migration_id,self.rows(),"admin")
        self.assertEqual(resumed["applied"],2)
        self.assertEqual(self.service.apply(self.migration_id,self.rows(),"admin")["applied"],2)
        changed=self.rows(); changed[0]['category']='personal'
        with self.assertRaisesRegex(ValueError,'different payload'):
            self.service.apply(self.migration_id,changed,'admin')

    def test_concurrent_content_change_is_conflict(self):
        rows=self.rows()
        self.memory.drawers.update(ids=['drawer_migration_a'],documents=['Newer content'],embeddings=[[1.0]+[0.0]*383])
        report=self.service.apply(self.migration_id,rows,'admin')
        self.assertEqual(report['conflicts'],1)
        self.assertNotIn('category',self.detail()[1])

    def test_rollback_preserves_newer_unrelated_metadata(self):
        self.service.apply(self.migration_id,self.rows(),'admin')
        self.memory.drawers.update(ids=['drawer_migration_a'],metadatas=[{'newer_note':'Keep this note'}])
        report=self.service.rollback(self.migration_id,'admin')
        self.assertEqual(report['conflicts'],1)
        self.assertEqual(self.detail()[1]['newer_note'],'Keep this note')
        self.assertEqual(self.detail()[1]['category'],'climate_central')

    def test_unknown_and_mixed_rows_are_not_assigned(self):
        for category in ('', 'mixed', 'unclassified'):
            rows=self.rows(); rows[0]['category']=category
            with self.assertRaises(ValueError):
                self.service.preview(rows)

    def test_migration_source_required(self):
        rows=self.rows(); rows[0]['source']=''
        with self.assertRaises(ValueError):
            self.service.preview(rows)

    def test_rollback_actor_is_durably_audited(self):
        self.service.apply(self.migration_id,self.rows(),'original-admin')
        self.service.rollback(self.migration_id,'rollback-admin')
        with self.service.db() as db:
            row=dict(db.execute('SELECT * FROM category_migrations WHERE id=?',(self.migration_id,)).fetchone())
        self.assertEqual(row.get('rollback_actor'),'rollback-admin')
        self.assertTrue(row.get('rolled_back_at'))

    def test_rollback_cannot_restart_a_completed_migration(self):
        self.service.apply(self.migration_id,self.rows(),'admin')
        self.service.rollback(self.migration_id,'admin')
        with self.assertRaisesRegex(ValueError,'rolled back'):
            self.service.apply(self.migration_id,self.rows(),'admin')
