"""studio/cloud/deploy.py as ``deploy``, loaded by its path, because the root deploy.py has the same name."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "studio_cloud_deploy", Path(__file__).resolve().parents[2] / "studio/cloud/deploy.py")
deploy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deploy)
