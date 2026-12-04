import sys,types,unittest,django,importlib.abc,importlib.machinery
from pathlib import Path
from django.conf import settings
class BlockFormat(importlib.abc.MetaPathFinder, importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.startswith('apps.') and 'format' in fullname.lower():return importlib.machinery.ModuleSpec(fullname,self)
 def create_module(self,spec):
  module=types.ModuleType(spec.name)
  def blocked(name):
   if name.startswith('__'): raise AttributeError(name)
   def forbidden(*args, **kwargs):
    raise AssertionError('forbidden format function called')
   return forbidden
  module.__getattr__=blocked
  return module
 def exec_module(self,module):pass
sys.meta_path.insert(0,BlockFormat())
sys.path.insert(0,str(Path.cwd()))
cfg=types.ModuleType('config.config');cfg.DB_CONFIG=cfg.DB_CONFIG_V2={'host':'127.0.0.1','port':1,'password':'','user':'fixture'};sys.modules[cfg.__name__]=cfg
settings.configure(BASE_DIR=Path.cwd(),DEBUG=False,SECRET_KEY='fixture',INSTALLED_APPS=['django.contrib.auth','django.contrib.contenttypes','apps.dx.dx_document','apps.dx.dx_layer1'],ROOT_URLCONF=__name__,ALLOWED_HOSTS=['testserver'],DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}})
urlpatterns=[];django.setup()
unittest.main(module=None,argv=['tests','-v',*sys.argv[1:]])
