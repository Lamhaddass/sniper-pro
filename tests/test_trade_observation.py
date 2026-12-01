"""Protected local trade observation with synthetic evidence only."""
from datetime import datetime, timedelta, timezone
import unittest

from localbot.chart_binding import ChartBinding
from localbot.trade_observation import TradeObservation
import test_visual_http as http_fixture


CONTEXT={'state':'observed','asset':'AUD/CHF','otc':True,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'}
ROW={'asset':'EUR/GBP (OTC)','duration':'00:01:00','stake':'5 $','shown_amount':'0.00 $','trade_id':None,'closed_at':None}


class TradeObservationTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,15,9,tzinfo=timezone.utc)
        self.binding=ChartBinding()
        self.id=self.binding.update(CONTEXT,self.now)['context_id']
        self.monitor=TradeObservation(self.binding,lambda:self.now)

    def update(self,rows,state='observed'):
        return self.monitor.update({'context_id':self.id,'state':state,'rows':rows})

    def test_visible_and_verified_close_are_distinct_and_expire(self):
        closed=dict(ROW,trade_id='a0123456-1234-1234-1234-123456789abc',closed_at='2026-11-15 08:00:02.196')
        self.update([ROW,closed])
        self.assertEqual([r['status'] for r in self.monitor.status()['rows']],['visible','closed'])
        self.now+=timedelta(seconds=10)
        self.assertEqual(self.monitor.status()['rows'],[])

    def test_account_switch_and_panel_close_clear_evidence(self):
        self.update([ROW])
        self.update([],'panel_closed')
        self.assertEqual(self.monitor.status()['rows'],[])
        self.update([ROW])
        self.binding.update(dict(CONTEXT,account_mode='real'),self.now)
        self.assertEqual(self.monitor.status()['rows'],[])
        self.assertEqual(self.monitor.status()['account_mode'],'real')
        self.assertEqual(self.update([ROW])['state'],'waiting_for_account')

    def test_partial_or_unexpected_evidence_does_not_cross_boundary(self):
        for row in [dict(ROW,closed_at='2026-11-15 08:00:00'),dict(ROW,token='secret'),dict(ROW,shown_amount='guessed loss')]:
            self.update([ROW])
            with self.assertRaises(ValueError):self.update([row])
            self.assertEqual(self.monitor.status()['rows'],[])


class TradeObservationHTTP(unittest.TestCase):
    setUp=http_fixture.VisualHTTPTests.setUp
    tearDown=http_fixture.VisualHTTPTests.tearDown
    request=http_fixture.VisualHTTPTests.request

    def test_ingest_and_read_require_local_session(self):
        for suffix in ('','/status'):
            route='/api/workspace/trades'+suffix
            self.assertEqual(self.request('POST',route,{}, {'X-Local-Token':'0'*64})[0],403)
            self.assertEqual(self.request('GET',route)[0],404)
        chart=self.state.chart_binding.update(CONTEXT)
        value={'context_id':chart['context_id'],'state':'observed','rows':[ROW]}
        self.assertEqual(self.request('POST','/api/workspace/trades',value)[0],200)
        code,_,observed=self.request('POST','/api/workspace/trades/status',{})
        self.assertEqual(code,200)
        self.assertEqual(observed['rows'],[dict(ROW,status='visible')])
