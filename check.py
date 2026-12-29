import bootstrap
import unittest, os
os.environ["PYTHONPATH"]=os.pathsep.join(str(bootstrap.ROOT / k) for k in bootstrap.MODULES)
suite = unittest.defaultTestLoader.discover(str(bootstrap.ROOT / "Tests"))
raise SystemExit(not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful())
