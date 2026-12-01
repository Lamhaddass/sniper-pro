"""A chart identity must never turn unrelated/stale CSV output into a live signal."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import http.client,json,tempfile,time,unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from localbot.chart_binding import ChartBinding,asset_identity
from localbot.server import BotState,make_server
from sniper.engine import Config

NOW=datetime(2026,10,28,12,tzinfo=timezone.utc)
def context(**changes):
    return dict({'state':'observed','asset':'CAD/JPY','otc':False,'step_seconds':300,'account_mode':'demo','page_origin':'https://quotex.com'},**changes)

def data(**changes):return dict({'kind':'user-csv-unverified','asset':'CAD/JPY'},**changes)

def complete_job(binding,available=None):
    snapshot={'asset':binding['asset']+(' (OTC)' if binding['otc'] else ''),'available_at':(available or NOW-timedelta(seconds=20)).isoformat(),
              'assumptions':{'step_seconds':binding['step_seconds']},'data':dict(data(),workspace_binding=binding),
              'agents':[{'agent':'decision','vote':'UP','score':.7}],'decision':{'vote':'UP'}}
    return {'id':'a'*32,'status':'complete','created_at':NOW.isoformat(),'workspace_binding':binding,'result':{'snapshot':snapshot}}

class BindingRules(unittest.TestCase):
    def setUp(self):
        self.state=ChartBinding();self.chart=self.state.update(context(),NOW)
        self.binding=self.state.bind({'context_id':self.chart['context_id']},Config(step_seconds=300),data(),NOW)

    def test_context_identity_is_stable_on_heartbeat_but_changes_with_market(self):
        heartbeat=self.state.update(context(),NOW+timedelta(seconds=2))
        self.assertEqual(self.chart['context_id'],heartbeat['context_id'])
        self.assertEqual(self.chart['context_started_at'],heartbeat['context_started_at'])
        for change in ({'asset':'USD/JPY'},{'otc':True},{'step_seconds':60},{'account_mode':'real'}):
            changed=self.state.update(context(**change),NOW)
            self.assertNotEqual(self.chart['context_id'],changed['context_id'])
            self.assertEqual(changed['context_started_at'],NOW.isoformat())

    def test_strict_metadata_rejects_secrets_urls_and_unknown_fields(self):
        for value in (context(token='secret'),context(page_origin='https://quotex.com/private'),context(asset='<script>'),context(step_seconds=True),context(otc='yes')):
            with self.subTest(value=value),self.assertRaises(ValueError):self.state.update(value,NOW)

    def test_asset_matching_preserves_otc_and_does_not_guess_aliases(self):
        self.assertEqual(asset_identity('cad/jpy (otc)'),('CAD/JPY',True))
        self.assertNotEqual(asset_identity('CADJPY'),asset_identity('CAD/JPY'))
        for asset in ('USD/JPY','CAD/JPY (OTC)'):
            with self.assertRaisesRegex(ValueError,'chart_asset_mismatch'):self.state.bind({'context_id':self.chart['context_id']},Config(step_seconds=300),data(asset=asset),NOW)

    def test_interval_and_synthetic_inputs_are_blocked(self):
        with self.assertRaisesRegex(ValueError,'interval_mismatch'):self.state.bind({'context_id':self.chart['context_id']},Config(),data(),NOW)
        with self.assertRaisesRegex(ValueError,'synthetic'):self.state.bind({'context_id':self.chart['context_id']},Config(step_seconds=300),data(kind='synthetic'),NOW)

    def test_missing_or_stale_identity_cannot_be_bound(self):
        with self.assertRaisesRegex(ValueError,'stale'):ChartBinding().bind({'context_id':'x'},Config(),data(),NOW)
        with self.assertRaisesRegex(ValueError,'stale'):self.state.bind({'context_id':self.chart['context_id']},Config(step_seconds=300),data(),NOW+timedelta(seconds=11))

    def test_real_account_binds_offline_research_but_ambiguous_mode_is_rejected(self):
        chart=self.state.update(context(account_mode='real'),NOW)
        binding=self.state.bind({'context_id':chart['context_id']},Config(step_seconds=300),data(),NOW)
        self.assertEqual(binding['account_mode'],'real')
        self.assertFalse(self.state.summary([complete_job(binding)],NOW)['price_feed_connected'])
        chart=self.state.update(context(account_mode='unknown'),NOW)
        with self.assertRaisesRegex(ValueError,'account_unverified'):
            self.state.bind({'context_id':chart['context_id']},Config(step_seconds=300),data(),NOW)

    def test_interrupted_or_rolled_back_heartbeat_gets_a_new_context(self):
        before=NOW-timedelta(seconds=1)
        self.assertFalse(self.state.view(before)['fresh'])
        clock_reset=self.state.update(context(),before)
        self.assertNotEqual(clock_reset['context_id'],self.chart['context_id'])
        later=self.state.update(context(),NOW+timedelta(seconds=11))
        self.assertNotEqual(later['context_id'],clock_reset['context_id'])

    def test_account_round_trip_cannot_restore_old_context(self):
        self.state.update(context(account_mode='real'),NOW+timedelta(seconds=1))
        again=self.state.update(context(),NOW+timedelta(seconds=2))
        self.assertNotEqual(again['context_id'],self.chart['context_id'])
        self.assertIsNone(self.state.summary([complete_job(self.binding)],NOW+timedelta(seconds=2))['snapshot'])

    def test_unknown_timeframe_does_not_use_file_interval_as_a_substitute(self):
        chart=self.state.update(context(step_seconds=None),NOW)
        with self.assertRaisesRegex(ValueError,'identity_unavailable'):self.state.bind({'context_id':chart['context_id']},Config(step_seconds=300),data(),NOW)

    def test_changed_chart_rejects_a_request_prepared_for_previous_chart(self):
        self.state.update(context(asset='USD/JPY'),NOW)
        with self.assertRaisesRegex(ValueError,'chart_changed'):self.state.bind({'context_id':self.chart['context_id']},Config(step_seconds=300),data(),NOW)

    def test_unbound_old_results_never_become_chart_analysis(self):
        job=complete_job(self.binding);job.pop('workspace_binding')
        summary=self.state.summary([job],NOW)
        self.assertEqual(summary['state'],'no_bound_data');self.assertIsNone(summary['snapshot'])
        self.assertTrue(all(a['vote']=='ABSTAIN' for a in summary['agents']))

    def test_bound_fresh_file_remains_research_and_not_a_broker_feed(self):
        summary=self.state.summary([complete_job(self.binding)],NOW)
        self.assertEqual(summary['state'],'bound_csv_research');self.assertIsNotNone(summary['snapshot'])
        for field in ('actionable','execution_enabled','price_feed_connected','source_provenance_verified'):self.assertFalse(summary[field])

    def test_context_change_removes_previously_ready_decision(self):
        jobs=[complete_job(self.binding)];self.state.update(context(otc=True),NOW)
        summary=self.state.summary(jobs,NOW);self.assertEqual(summary['state'],'chart_changed');self.assertIsNone(summary['snapshot'])

    def test_disconnected_context_invalidates_fresh_file_immediately(self):
        summary=self.state.summary([complete_job(self.binding)],NOW+timedelta(seconds=11))
        self.assertEqual(summary['state'],'chart_context_stale');self.assertIsNone(summary['snapshot'])

    def test_old_and_future_file_timestamps_do_not_produce_a_current_decision(self):
        for available in (NOW-timedelta(seconds=601),NOW+timedelta(seconds=1)):
            summary=self.state.summary([complete_job(self.binding,available)],NOW)
            self.assertEqual(summary['state'],'chart_data_stale');self.assertIsNone(summary['snapshot'])

    def test_snapshot_binding_is_rechecked_not_just_job_metadata(self):
        job=complete_job(self.binding);job['result']['snapshot']['data']['workspace_binding']=None
        self.assertEqual(self.state.summary([job],NOW)['state'],'chart_binding_mismatch')

    def test_unavailable_page_or_different_account_hides_previous_csv_decision(self):
        for change,reason in (({'state':'unavailable'},'chart_unavailable'),({'account_mode':'real'},'chart_changed')):
            self.state.update(context(**change),NOW);summary=self.state.summary([complete_job(self.binding)],NOW)
            self.assertEqual(summary['state'],reason);self.assertIsNone(summary['snapshot'])

class BindingHTTP(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.state=BotState(self.temp.name);self.server=make_server(self.state,0)
        self.port=self.server.server_address[1];self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True);self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(3);self.state.close();self.temp.cleanup()
    def request(self,path,body=None,token=None):
        origin=f'http://127.0.0.1:{self.port}';headers={'Origin':origin,'X-Local-Token':self.state.token if token is None else token,'Content-Type':'application/json'}
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        try:
            conn.request('GET' if body is None else 'POST',path,body=None if body is None else json.dumps(body),headers=headers)
            response=conn.getresponse();return response.status,json.loads(response.read())
        finally:conn.close()
    def test_context_bridge_requires_local_session_and_redacted_schema(self):
        self.assertEqual(self.request('/api/workspace/context',context(),token='x'*64)[0],403)
        self.assertEqual(self.request('/api/workspace/context',context(token='secret'))[0],400)
        status,result=self.request('/api/workspace/context',context());self.assertEqual(status,200)
        self.assertFalse(result['context']['price_feed_connected'])
        self.assertEqual(self.request('/api/workspace/analysis')[1]['state'],'no_bound_data')
    def test_synthetic_binding_cannot_enter_worker_queue(self):
        chart=self.request('/api/workspace/context',context())[1]['context']
        status,result=self.request('/api/analyze',{'demo':True,'workspace_binding':{'context_id':chart['context_id']}})
        self.assertEqual(status,400);self.assertIn('synthetic',result['detail']);self.assertFalse(self.state.jobs)

    def test_browser_candle_endpoint_is_protected_and_rejects_unmatched_data(self):
        self.assertEqual(self.request('/api/workspace/candles',{},token='x'*64)[0],403)
        self.assertEqual(self.request('/api/workspace/candles',{})[0],400)
        self.request('/api/workspace/context',context())
        self.assertIsNone(self.request('/api/workspace/analysis')[1]['snapshot'])

if __name__=='__main__':unittest.main()
