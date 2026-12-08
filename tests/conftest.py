"""测试全局配置：强制离线抽取，禁止测试期间访问真实模型。"""
import os

os.environ["MEMORY_LLM_PROVIDER"] = "stub"
os.environ.setdefault("MEMORY_CTX_CLAIMS", "40")


def pytest_configure(config):
    # 双保险：即使 config 已在别处导入，也把模块级常量钉死为 stub
    try:
        from app.pipeline import extract, merge
        extract.LLM_PROVIDER = "stub"
        merge.LLM_PROVIDER = "stub"
    except Exception:
        pass
