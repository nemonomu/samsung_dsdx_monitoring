"""L1 local projection rejects incomplete data and preserves observable changes."""
import copy
import unittest
from unittest.mock import patch
from tests.golden.compare import differences
from tests.golden import l1_compare_local as compare


class L1LocalCompareTests(unittest.TestCase):
    def test_partial_fails_and_status_count_order_are_compared(self):
        day='2026-10-01'
        row={'retailer':'Amazon','status':'PENDING','count':0}
        payload={'target_date':day,'checks':[{'check_type':'retail','status':'PENDING',
                  'categories':[{'name':'TV','retailers':[row,{'retailer':'Bestbuy','status':'OK','count':2}]}]}],
                 'summary':{'status':'PENDING'}}
        snap={'provenance':{'kind':'isolated_local_application_get'},'results':{day:{'attempts':[{'ready':True,'http':200,'response':payload}]}}}
        with patch.object(compare,'REQUIRED_DATES',{day}), patch.object(compare,'REQUIRED_CHECKS',{'retail'}):
            output, errors=compare.project(snap)
            self.assertEqual(errors,[])
            changed=copy.deepcopy(snap)
            changed['results'][day]['attempts'][0]['response']['checks'][0]['categories'][0]['retailers'][0]['status']='CRITICAL'
            changed['results'][day]['attempts'][0]['response']['checks'][0]['categories'][0]['retailers'][0]['count']=7
            changed['results'][day]['attempts'][0]['response']['checks'][0]['categories'][0]['retailers'].reverse()
            self.assertTrue(differences(output,compare.project(changed)[0]))
            nested = copy.deepcopy(snap)
            nested['results'][day]['attempts'][0]['response']['checks'][0]['categories'][0]['retailers'][0]['status']='ERROR'
            self.assertTrue(compare.project(nested)[1])
            snap['results'][day]['attempts'][0]['ready']=False
            self.assertTrue(compare.project(snap)[1])

if __name__ == '__main__':
    unittest.main()
