# -*- coding: utf-8 -*-
"""TraceMemo 本地只读 API 客户端与 Windows DPAPI/AES-GCM 鉴权模块。"""

import base64
import ctypes
import json
import logging
import os
import subprocess
import time
from typing import Optional

import requests

from .config import AppConfig

if os.name == "nt":
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]
else:
    DATA_BLOB = None


def unprotect_dpapi(encrypted_bytes: bytes) -> Optional[bytes]:
    """在 Windows 上调用 CryptUnprotectData 解密 DPAPI 密文。"""
    if os.name != "nt" or DATA_BLOB is None:
        return None
    blob_in = DATA_BLOB(
        len(encrypted_bytes),
        ctypes.cast(ctypes.create_string_buffer(encrypted_bytes), ctypes.POINTER(ctypes.c_byte)),
    )
    blob_out = DATA_BLOB()
    if ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    return None


def get_tracememo_token(cfg: AppConfig) -> Optional[str]:
    """优先使用配置/环境变量中的 Token，否则从本地 TraceMemo 安全存储解密。"""
    token = (
        cfg.tracememo_api_token
        or os.environ.get("TRACEMEMO_API_TOKEN")
        or os.environ.get("WECHATEXPLORER_API_TOKEN")
    )
    if token:
        return token

    if os.name != "nt":
        return None

    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        local_state_path = os.path.expandvars(r"%APPDATA%\TraceMemo\Local State")
        token_bin_path = os.path.expandvars(r"%APPDATA%\TraceMemo\local-api-token.bin")
        if not os.path.exists(local_state_path) or not os.path.exists(token_bin_path):
            return None

        with open(local_state_path, "r", encoding="utf-8") as f:
            local_state = json.load(f)
        enc_key = base64.b64decode(local_state["os_crypt"]["encrypted_key"])[5:]
        master_key = unprotect_dpapi(enc_key)
        if not master_key:
            return None

        with open(token_bin_path, "rb") as f:
            enc_token = f.read()

        nonce = enc_token[3:15]
        ciphertext_and_tag = enc_token[15:]
        token_bytes = AESGCM(master_key).decrypt(nonce, ciphertext_and_tag, None)
        return token_bytes.decode("utf-8")
    except Exception as e:
        logging.error(f"解密 TraceMemo Token 失败: {e}")
        return None


def ensure_tracememo_running(cfg: AppConfig) -> tuple[bool, Optional[str]]:
    """探测 TraceMemo Reader 健康状态，未响应时按配置尝试拉起。"""
    try:
        resp = requests.get(f"{cfg.tracememo_api_url}/health", timeout=1)
        if resp.status_code == 200:
            return True, None
    except Exception as e:
        health_err = str(e)
    else:
        health_err = f"HTTP {resp.status_code}"

    logging.info("检测到 TraceMemo Reader 未响应，正在尝试自动拉起...")
    try:
        tracememo_exe = cfg.tracememo_exe_path
        if not tracememo_exe:
            logging.warning("未配置 TRACEMEMO_EXE_PATH，跳过自动拉起 TraceMemo（如需自动拉起请在 .env 中配置）")
            return False, f"TraceMemo /health 不可达 ({health_err})，且未配置 TRACEMEMO_EXE_PATH"
        if not os.path.exists(tracememo_exe):
            logging.warning(f"配置的 TRACEMEMO_EXE_PATH 不存在: {tracememo_exe}")
            return False, f"TraceMemo /health 不可达 ({health_err})，且可执行文件不存在: {tracememo_exe}"
        subprocess.Popen([tracememo_exe], cwd=os.path.dirname(tracememo_exe))
        for _ in range(8):
            time.sleep(1)
            try:
                if requests.get(f"{cfg.tracememo_api_url}/health", timeout=1).status_code == 200:
                    logging.info("TraceMemo Reader 已成功自动启动并恢复通信！")
                    return True, None
            except Exception:
                pass
        return False, "尝试拉起 TraceMemo 后等待超时，/health 仍未就绪"
    except Exception as e:
        logging.error(f"拉起 TraceMemo 发生异常: {e}")
        return False, f"拉起 TraceMemo 异常: {e}"


def fetch_group_messages(
    cfg: AppConfig,
    group_id: str,
    token: str,
    timeout: int = 10,
) -> tuple[Optional[list[dict]], Optional[str]]:
    """严格只读拉取指定群聊的消息列表。"""
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{cfg.tracememo_api_url}/chatlog"
    params = {"talker": group_id}
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=timeout)
        if resp.status_code != 200:
            err = f"HTTP {resp.status_code} - {resp.text}"
            logging.error(f"请求 TraceMemo API 失败 ({group_id}): {err}")
            return None, err
        data = resp.json()
        return data.get("messages", []), None
    except Exception as e:
        logging.error(f"连接 TraceMemo 发生异常 ({group_id}): {e}")
        return None, str(e)
