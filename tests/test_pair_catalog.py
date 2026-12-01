"""Public visible-menu names are a persisted catalogue, never a price feed."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import json,tempfile,unittest

from localbot.market_watch import MarketWatch
from localbot.chart_binding import ChartBinding
import test_live_feed as feeds

DIGEST='a'*64
MENU={'source':'visible_asset_menu','complete':True,'reason':'end_reached',
      'page_origin':'https://quotex.com','page_path':'/en/demo-trade','scanned_rows':3}
NAMES=['EUR/USD','EUR/USD (OTC)','USD/JPY']

class PairCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'watch';self.binding=ChartBinding()
        self.watch=MarketWatch(self.binding,self.root)

    def observe(self,names=None,discovery=None,now=feeds.NOW):
        value={'pairs':NAMES if names is None else names,'adapter_sha256':DIGEST}
        if discovery is not None:value['discovery']=discovery
        return self.watch.observe_pairs(value,now)

    def test_legacy_payload_retains_names_without_invented_menu_or_price_provenance(self):
        value=self.observe()
        self.assertEqual(value['pairs'],NAMES);self.assertEqual(value['catalog_count'],3)
        self.assertEqual(value['discovery']['source'],'visible_labels')
        self.assertFalse(value['discovery']['complete']);self.assertIsNone(value['discovery']['page_origin'])
        self.assertFalse(value['all_broker_pairs_verified']);self.assertEqual(self.watch.views(feeds.NOW),[])
        self.assertEqual(self.watch.streams,{});self.assertEqual(self.watch.live,{})

    def test_public_menu_metadata_and_names_survive_restart_as_explicit_stale_cache(self):
        first=self.observe(discovery=MENU)
        self.assertFalse(first['discovery']['stale']);self.assertFalse(first['discovery']['from_cache'])
        restart=MarketWatch(self.binding,self.root);value=restart.inventory(feeds.NOW)
        self.assertEqual(value['pairs'],NAMES);self.assertTrue(value['discovery']['from_cache'])
        self.assertTrue(value['discovery']['stale']);self.assertTrue(value['discovery']['complete'])
        self.assertEqual(value['discovery']['observed_at'],feeds.NOW.isoformat())
        self.assertFalse(value['all_broker_pairs_verified']);self.assertEqual(restart.views(feeds.NOW),[])

    def test_new_explicit_menu_scan_revalidates_cache_without_making_streams(self):
        self.observe(discovery=MENU);self.watch=MarketWatch(self.binding,self.root)
        value=self.observe(discovery=MENU,now=feeds.NOW+timedelta(seconds=20))
        self.assertFalse(value['discovery']['from_cache']);self.assertFalse(value['discovery']['stale'])
        self.assertEqual(value['discovery']['pair_count'],3);self.assertEqual(self.watch.streams,{})

    def test_catalogue_becomes_stale_by_time_or_future_clock(self):
        self.observe(discovery=MENU)
        for offset in (-1,900,901):
            self.assertTrue(self.watch.inventory(feeds.NOW+timedelta(seconds=offset))['discovery']['stale'])
        self.assertFalse(self.watch.inventory(feeds.NOW+timedelta(seconds=899))['discovery']['stale'])

    def test_routine_selected_header_does_not_overwrite_richer_menu_evidence(self):
        self.observe(discovery=MENU);expected=deepcopy(self.watch.discovery)
        header=dict(MENU,source='visible_selected_asset',complete=False,reason='visible_only',scanned_rows=1)
        self.observe(['USD/IDR (OTC)'],header,feeds.NOW+timedelta(seconds=10))
        self.observe(['GBP/JPY'],now=feeds.NOW+timedelta(seconds=12))
        self.assertEqual(self.watch.discovery,expected)
        self.assertEqual(self.watch.catalog,set(NAMES+['USD/IDR (OTC)','GBP/JPY']))
        self.assertEqual(MarketWatch(self.binding,self.root).catalog,self.watch.catalog)

    def test_partial_scan_evidence_is_preserved_without_global_completeness_claim(self):
        value=self.observe(discovery=dict(MENU,complete=False,reason='scroll_limit'))
        self.assertEqual(value['discovery']['reason'],'scroll_limit')
        self.assertFalse(value['discovery']['complete']);self.assertFalse(value['all_broker_pairs_verified'])

    def test_failed_empty_refresh_keeps_names_and_replaces_old_success_evidence(self):
        self.observe(discovery=MENU)
        failed=dict(MENU,complete=False,reason='menu_unavailable',scanned_rows=0)
        now=feeds.NOW+timedelta(seconds=30)
        value=self.observe([],failed,now)
        self.assertEqual(value['pairs'],NAMES);self.assertEqual(value['discovery']['reason'],'menu_unavailable')
        self.assertFalse(value['discovery']['complete']);self.assertEqual(value['discovery']['pair_count'],0)
        self.assertTrue(value['discovery']['stale'])
        self.assertEqual(value['discovery']['observed_at'],now.isoformat())
        restart=MarketWatch(self.binding,self.root).inventory(now)
        self.assertEqual(restart['pairs'],NAMES);self.assertEqual(restart['discovery']['reason'],'menu_unavailable')
        self.assertTrue(restart['discovery']['stale'])

    def test_unknown_badge_does_not_block_name_discovery_or_create_analysis(self):
        self.binding.update({'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,
                             'account_mode':'unknown','page_origin':'https://quotex.com'},feeds.NOW)
        self.observe(discovery=MENU)
        self.assertEqual(self.watch.views(feeds.NOW),[]);self.assertEqual(len(self.watch.catalog),3)

    def test_invalid_names_extra_fields_or_digest_leave_previous_disk_unchanged(self):
        self.observe(discovery=MENU);before=self.watch.catalog_path.read_bytes()
        invalid=[{'pairs':['EURUSD'],'adapter_sha256':DIGEST},
                 {'pairs':['EUR/USD',True],'adapter_sha256':DIGEST},
                 {'pairs':NAMES,'adapter_sha256':'bad'},
                 {'pairs':NAMES,'adapter_sha256':DIGEST,'ssid':'NEVER_STORE'},
                 {'pairs':['EUR/USD']*501,'adapter_sha256':DIGEST}]
        for payload in invalid:
            with self.subTest(payload=payload),self.assertRaises(ValueError):self.watch.observe_pairs(payload,feeds.NOW)
        self.assertEqual(self.watch.catalog_path.read_bytes(),before);self.assertEqual(self.watch.catalog,set(NAMES))

    def test_discovery_rejects_nonofficial_origins_private_urls_and_unbounded_fields(self):
        self.observe(discovery=MENU);before=self.watch.catalog_path.read_bytes()
        bad=[{'page_origin':'https://quotex.com.evil.test'},
             {'page_origin':'https://user:pass@quotex.com'},
             {'page_path':'/en/demo-trade?ssid=SECRET'},
             {'page_path':'/private/token'}, {'scanned_rows':True},{'scanned_rows':501},
             {'scanned_rows':2},{'source':'private_api'}, {'complete':'true'},
             {'source':'visible_selected_asset'}, {'reason':'timeout'}, {'extra':'NEVER_STORE'}]
        for change in bad:
            with self.subTest(change=change),self.assertRaises(ValueError):self.observe(discovery=dict(MENU,**change))
        self.assertEqual(self.watch.catalog_path.read_bytes(),before)

    def test_sorted_unique_bounded_catalogue_has_no_order_or_payout_state(self):
        names=[f'{chr(65+i//26)}{chr(65+i%26)}A/USD' for i in range(500)]
        value=self.observe(names);self.assertEqual(value['catalog_count'],500)
        self.observe(['ZZZ/YYY']);self.assertEqual(len(self.watch.catalog),500)
        saved=json.loads(self.watch.catalog_path.read_text())
        self.assertEqual(set(saved),{'version','pairs','discovery'})
        self.assertNotIn('payout',json.dumps(saved));self.assertNotIn('balance',json.dumps(saved))

    def test_corrupt_cache_is_not_used_and_is_not_rewritten_during_load(self):
        self.root.mkdir();bad=b'{"version":1,"pairs":["INVALID"],"discovery":null}'
        (self.root/'catalog.json').write_bytes(bad);watch=MarketWatch(self.binding,self.root)
        self.assertEqual(watch.inventory(feeds.NOW)['pairs'],[])
        self.assertEqual(watch.inventory()['catalog_storage_error'],'invalid_pair_catalog_storage')
        self.assertEqual(watch.catalog_path.read_bytes(),bad)

    def test_corrupt_discovery_cache_does_not_restore_names(self):
        self.observe(discovery=MENU);saved=json.loads(self.watch.catalog_path.read_text())
        for change in ({'observed_at':'not a timestamp'},{'pair_count':4,'scanned_rows':4}):
            bad=deepcopy(saved);bad['discovery'].update(change);self.watch.catalog_path.write_text(json.dumps(bad))
            self.assertEqual(MarketWatch(self.binding,self.root).catalog,set())

    def test_atomic_replace_failure_preserves_previous_file_and_memory(self):
        self.observe(discovery=MENU);before=self.watch.catalog_path.read_bytes();old=deepcopy(self.watch.discovery)
        with patch('localbot.market_watch.os.replace',side_effect=OSError('simulated disk failure')):
            with self.assertRaisesRegex(ValueError,'pair_catalog_write_failed'):self.observe(['GBP/JPY'],dict(MENU,scanned_rows=1))
        self.assertEqual(self.watch.catalog_path.read_bytes(),before);self.assertEqual(self.watch.catalog,set(NAMES))
        self.assertEqual(self.watch.discovery,old);self.assertEqual(self.watch.inventory()['catalog_storage_error'],'pair_catalog_write_failed')

    def test_unchanged_legacy_heartbeat_does_not_write_catalogue_every_poll(self):
        self.observe()
        with patch('localbot.market_watch.os.replace',side_effect=AssertionError('unnecessary write')):
            self.observe(now=feeds.NOW+timedelta(seconds=5))

    def test_watch_received_names_are_persisted_without_caching_live_prices(self):
        case=feeds.BrowserFeedTests();case.setUp();self.addCleanup(case.temp.cleanup)
        watch=MarketWatch(case.binding,self.root)
        book=dict(case.payload);book.pop('adapter_sha256')
        value={'context_id':case.chart['context_id'],'books':[book],'catalog':['USD/JPY'],'adapter_sha256':DIGEST}
        watch.update(value,feeds.NOW)
        restart=MarketWatch(case.binding,self.root)
        self.assertEqual(restart.catalog,{'EUR/USD (OTC)','USD/JPY'})
        self.assertEqual(restart.streams,{});self.assertEqual(restart.views(feeds.NOW),[])
        self.assertNotIn('open',watch.catalog_path.read_text());self.assertNotIn('bars',watch.catalog_path.read_text())

if __name__=='__main__':unittest.main()
