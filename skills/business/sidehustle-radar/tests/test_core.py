import tempfile
import time
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app import create_app

class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / 'resources'
        root.mkdir()
        (root / 'sample.txt').write_text('synthetic resource')
        (root.parent / 'secret.txt').write_text('outside')
        self.client = TestClient(create_app('sqlite://', 'synthetic-admin-key-24-chars', root))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.a = {'Authorization': 'Bearer synthetic-admin-key-24-chars'}
        self.source = {'name':'Synthetic test source','allow_preview':True,'allow_member':True,'rights_note':'test fixture only'}
        self.sid = self.client.put('/admin/sources',json=self.source,headers=self.a).json()['id']
        self.item = dict(source_id=self.sid,external_id='one',title='AI example',summary='Public description',content='PRIVATE-TUTORIAL',category='AI',kind='project',tags=['AI'],has_tutorial=True,published_at=1,resources=[{'name':'test','file':'sample.txt','deliverable':True},{'name':'outside','file':'../secret.txt','deliverable':True},{'name':'unapproved','url':'https://example.com/hidden','deliverable':False}])
        self.id = self.client.put('/admin/intelligence',json=self.item,headers=self.a).json()['id']
        self.path = f'/intelligence/{self.id}'
        self.uid = self.client.post('/admin/users',headers=self.a).json()
        self.u = {'Authorization':'Bearer '+self.uid['token']}

    def publish(self):
        self.assertEqual(self.client.put(f'/admin/intelligence/{self.id}/status',json={'status':'published'},headers=self.a).status_code,200)

    def grant(self,until):
        self.assertEqual(self.client.put(f'/admin/users/{self.uid["id"]}/membership',json={'member_until':until},headers=self.a).status_code,200)

    def test_draft_and_dedup(self):
        self.assertEqual(self.client.get(self.path).status_code,404)
        self.publish()
        self.assertTrue(self.client.put('/admin/intelligence',json=self.item,headers=self.a).json()['unchanged'])
        duplicate=self.client.put('/admin/intelligence',json={**self.item,'external_id':'two'},headers=self.a).json()
        self.assertIn(self.id,duplicate['duplicate_ids'])
        self.assertEqual(len(self.client.get('/intelligence').json()['items']),1)
        self.client.put('/admin/intelligence',json={**self.item,'summary':'edited'},headers=self.a)
        self.assertEqual(self.client.get(self.path).status_code,404)

    def test_permissions_and_expiry(self):
        self.publish()
        self.assertNotIn('PRIVATE-TUTORIAL',self.client.get(self.path).text)
        self.assertNotIn('sample.txt',self.client.get(self.path).text)
        self.assertEqual(self.client.get('/intelligence',params={'q':'PRIVATE-TUTORIAL'}).json()['items'],[])
        self.assertEqual(self.client.get(self.path+'/content',headers=self.u).status_code,403)
        self.assertEqual(self.client.get(self.path+'/resources').status_code,403)
        self.grant(int(time.time())+3600)
        self.assertEqual(self.client.get(self.path+'/content',headers=self.u).json()['content'],'PRIVATE-TUTORIAL')
        self.assertEqual(len(self.client.get(self.path+'/resources',headers=self.u).json()),2)
        self.assertEqual(self.client.get(self.path+'/resources/0/download',headers=self.u).text,'synthetic resource')
        self.assertEqual(self.client.get(self.path+'/resources/1/download',headers=self.u).status_code,404)
        self.assertEqual(self.client.get(self.path+'/resources/2/download',headers=self.u).status_code,404)
        self.grant(0)
        self.assertEqual(self.client.get(self.path+'/content',headers=self.u).status_code,403)

    def test_revoke_source_and_admin(self):
        self.publish(); self.grant(int(time.time())+3600)
        self.assertEqual(self.client.get('/admin/intelligence').status_code,401)
        self.assertEqual(self.client.get('/membership',headers={'Authorization':'Bearer fake'}).status_code,401)
        self.client.put('/admin/sources',json={**self.source,'allow_member':False},headers=self.a)
        self.assertEqual(self.client.get(self.path+'/content',headers=self.u).status_code,404)
        self.assertEqual(self.client.get(self.path+'/resources',headers=self.u).json(),[])
        self.client.put('/admin/sources',json={**self.source,'allow_preview':False},headers=self.a)
        self.assertEqual(self.client.get(self.path).status_code,404)

    def test_feedback(self):
        self.publish()
        r=self.client.put(self.path+'/feedback',json={'rating':4,'comment':'test'},headers=self.u).json()
        self.assertIsNone(self.client.get(self.path).json()['score'])
        self.client.put('/admin/feedback/'+str(r['id']),json={'approved':True},headers=self.a)
        self.assertEqual(self.client.get(self.path).json()['score'],4)
        self.assertEqual(len(self.client.get(self.path+'/feedback').json()),1)
        self.client.put(self.path+'/feedback',json={'rating':2},headers=self.u)
        self.assertIsNone(self.client.get(self.path).json()['score'])
        self.assertEqual(self.client.get(self.path+'/feedback').json(),[])

if __name__=='__main__':
    unittest.main()
