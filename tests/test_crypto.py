from __future__ import annotations

import random

import pytest

from xiaomang import crypto


def test_xm_dig_matches_live_h5_vectors():
    assert crypto.xm_dig_v1("?a=1&b=2") == "833f2b6c66204047467acf7c2d8a12c5"
    assert (
        crypto.xm_dig_v1("?a=1&b=2", {"z": 3, "a": "", "n": None})
        == "e00c0002ea00f01442ed66666d729f9c"
    )
    assert (
        crypto.xm_dig_v1(
            "?app_key=test&dysign=abc&x=",
            {"z": 3, "a": "", "n": None},
        )
        == "a4cff2fbb39d89ca53cb165c19ab6546"
    )
    assert crypto.xm_dig_v1("?x=1&x=2", "") == "7b3dd9372bf91f3450d2538eb7fed9aa"


def test_xm_dig_removes_empty_query_values():
    assert (
        crypto.xm_dig_v1("?a=1&empty=&app_key=xmweb")
        == crypto.xm_dig_v1("?a=1&app_key=xmweb")
    )


def test_dy_sign_matches_browser_test_vector():
    assert (
        crypto.dy_sign("test-uuid", "2026060801", 1700000000000)
        == "su+pABZL2fBlBH8ThWNCIGa6AjV2P36LEqiHrD5KQoog4e6tg9UafwBZww2UY+4f"
    )


def test_ma_sign_once_matches_browser_test_vector():
    salt = (int((0.123456 * 2**32) // 1) + 1) * 38833
    assert (
        crypto.ma_sign_once("test-uuid", "2026060801", 1700000000000, salt)
        == "JIfxqVQiqT7cbNTFBSAyLQ8W7UUZDUGuoi3iTnf9hbR8J/+f09RO0qpoP5/kQ9F8+t2ilTvVCDlCD2KA038b8Q+5sT4dUQSE"
    )


def test_ma_sign_proof_of_work_condition():
    rng = random.Random(1234)
    result = crypto.ma_sign(
        "test-uuid",
        "",
        1700000000000,
        big="2xiaomang",
        si="xm",
        rng=rng,
    )
    assert result <= "2xiaomang"
    assert "xm" in result


def test_aes_login_fields_match_browser_test_vectors():
    assert (
        crypto.aes_ecb_encrypt_base64("13800138000")
        == "LbYCcQS0f0ujbThxkWgv9g=="
    )
    assert crypto.aes_ecb_encrypt_base64("123456") == "zD/W4mlIt8ux5SwHAsykgQ=="
    assert crypto.aes_ecb_encrypt_base64("") == ""


def test_sms_sign_sorted_lowercase_md5():
    expected = crypto.md5_hex(
        "invoker=mecom&mobile=13800138000&operation=mobilecodelogin&secret_key=2121mab10235cb"
    )
    assert crypto.sms_sign("13800138000") == expected


def test_unknown_parameters_raise_a_clear_network_free_error():
    with pytest.raises(RuntimeError):
        crypto.ma_sign(
            "test-uuid",
            "",
            1700000000000,
            max_attempts=0,
        )
