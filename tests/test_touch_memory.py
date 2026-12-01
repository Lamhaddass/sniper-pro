from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from localbot.chart_binding import ChartBinding
from localbot.touch_memory import TouchMemory
import test_visual_http as http_fixture


CONTEXT={'state':'observed','asset':'AUD/CHF','otc':True,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'}


class TouchMemoryTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'memory.json'
        self.now=datetime(2026,11,16,8,tzinfo=timezone.utc)
        self.binding=ChartBinding()
        self.id=self.binding.update(CONTEXT,self.now)['context_id']
        self.memory=TouchMemory(self.binding,self.path,lambda:self.now)

    def payload(self,**fields):
        return {'context_id':self.id,'view':'chart','controls':['asset_picker','buy'],
                'visible_count':4,'unknown_count':2,**fields}

    def test_learning_accumulates_known_categories_and_survives_restart(self):
        self.assertEqual(self.memory.observe(self.payload())['state'],'off')
        self.assertFalse(self.path.exists())
        self.memory.settings(True)
        self.memory.observe(self.payload())
        self.memory.observe(self.payload(controls=['chart_tools'],visible_count=2,unknown_count=1))
        restored=TouchMemory(self.binding,self.path,lambda:self.now)
        self.assertFalse(restored.status()['enabled'])
        view=restored.status()['views'][0]
        self.assertEqual(view['controls'],['asset_picker','buy','chart_tools'])
        self.assertEqual((view['visible_count'],view['unknown_count']),(2,1))

    def test_cannot_learn_raw_labels_or_from_stale_account_context(self):
        self.memory.settings(True)
        with self.assertRaises(ValueError):self.memory.observe(self.payload(controls=['user@email.test']))
        with self.assertRaises(ValueError):self.memory.observe(self.payload(click='buy'))
        self.binding.update(dict(CONTEXT,account_mode='real'),self.now)
        self.assertEqual(self.memory.observe(self.payload())['state'],'waiting_for_account')
        self.assertFalse(self.path.exists())


class TouchMemoryHTTP(unittest.TestCase):
    setUp=http_fixture.VisualHTTPTests.setUp
    tearDown=http_fixture.VisualHTTPTests.tearDown
    request=http_fixture.VisualHTTPTests.request

    def test_routes_require_local_session_and_expose_no_execution_command(self):
        root='/api/workspace/touch-memory/'
        self.assertEqual(self.request('POST',root+'settings',{'enabled':True},{'X-Local-Token':'0'*64})[0],403)
        self.assertEqual(self.request('POST',root+'execute',{})[0],404)
        self.assertEqual(self.request('POST',root+'settings',{'enabled':True})[0],200)
        code,_,chart=self.request('POST','/api/workspace/context',CONTEXT)
        self.assertEqual(code,200)
        self.assertTrue(chart['touch_learning'])
        evidence={'context_id':chart['context']['context_id'],'view':'trades','controls':['trades'],
                  'visible_count':2,'unknown_count':1}
        self.assertEqual(self.request('POST',root+'observe',evidence)[0],200)
        _,_,status=self.request('POST',root+'status',{})
        self.assertEqual(status['views'][0]['controls'],['trades'])
