import os,sys,unittest
from pathlib import Path

class MemoryLimitTest(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows Job Object test')
    def test_kernel_blocks_allocation_above_job_limit(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from test_memory_limits import enforcement_probe
        result=enforcement_probe()
        self.assertTrue(result['allocation_blocked'])
        self.assertEqual(result['limit_bytes'],64*1024**2)
        self.assertEqual(result['exit_code'],23)

if __name__=='__main__':unittest.main()
