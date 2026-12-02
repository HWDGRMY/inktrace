"""手写轨迹采集：数据读取、转换与本地服务。"""

from .io import SCHEMA, load_capture, page_metrics, validate

__version__ = "0.1.0"

__all__ = ["SCHEMA", "load_capture", "page_metrics", "validate", "__version__"]
