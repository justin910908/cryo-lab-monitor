"""pytest 共用設定：讓 tests/ 內可以直接 import magnet_app 的模組，並在每個測試前後重設使用者上限。"""
import faulthandler
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 測試用自己的磁鐵設定（tests/magnet_config_for_tests.json）：不依賴使用者本機的 magnet_config.json，
# 也不依賴範例檔。必須在 import vector_sweep_core 之前設定（設定檔在 import 時載入）。
TEST_MAGNET_CONFIG_FILE = os.path.join(HERE, "magnet_config_for_tests.json")
os.environ["MAGNET_CONFIG_FILE"] = TEST_MAGNET_CONFIG_FILE
# 測試固定用中文介面：既有的測試比對的是中文訊息，而且結果不能隨這台電腦的語系或 settings.json 改變。
# 環境變數也設好，測試啟動的子程序才會是同一個語言。必須在 import 其他模組之前。
os.environ["MAGNET_APP_LANG"] = "zh"
import i18n                        # noqa: E402
i18n.set_language("zh")

import pytest                      # noqa: E402

import vector_sweep_core as core   # noqa: E402

assert core.MAGNET_CONFIG_ERROR is None, core.MAGNET_CONFIG_ERROR
assert os.path.samefile(core.MAGNET_CONFIG_FILE, TEST_MAGNET_CONFIG_FILE), \
    "vector_sweep_core 在 conftest 之前就被 import 了：測試沒有用到測試設定"


@pytest.fixture(autouse=True)
def _hang_guard():
    """任何測試卡住超過 120 秒：印出所有執行緒的堆疊並結束程序，不會無限掛著（只用標準函式庫）。"""
    faulthandler.dump_traceback_later(120, exit=True)
    yield
    faulthandler.cancel_dump_traceback_later()


@pytest.fixture(autouse=True)
def _force_chinese():
    """每個測試前後都把語言設回中文（test_i18n.py 會切換語言）。"""
    os.environ["MAGNET_APP_LANG"] = "zh"
    i18n.set_language("zh")
    yield
    os.environ["MAGNET_APP_LANG"] = "zh"
    i18n.set_language("zh")


@pytest.fixture(autouse=True)
def _reset_user_limits():
    core.set_user_limits()
    yield
    core.set_user_limits()
