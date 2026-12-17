from test import test_category_api as fixtures


class MigrationAPITests(fixtures.CategoryAPITests):
    async def test_migration_authorization(self):
        path='/api/categories/migration/preview'
        self.assertEqual((await self.client.post(path,json={})).status_code,401)
        self.assertEqual((await self.client.post(path,json={},headers={'Authorization':'Bearer codex-test-token'})).status_code,403)
        self.assertEqual((await self.client.post(path,json={},headers={'Authorization':'Bearer admin-test-token','Origin':'https://evil.test'})).status_code,403)
        authorized=await self.client.post(path,json={'rows':[]},headers={'Authorization':'Bearer admin-test-token'})
        self.assertEqual(authorized.status_code,400)
        self.assertIn('reviewed rows',authorized.json()['detail'])
