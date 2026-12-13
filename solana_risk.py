"""On-chain Solana risk flags for the tokens a backtest actually traded.

CoinGecko says which tokens have a price. The Solana RPC says who can still change them:
a mint with a live mint authority can be inflated, and a live freeze authority can freeze
holder accounts. A price backtest cannot see either, which is exactly the risk a long-tail
buyer meets first.

Everything here degrades to `unknown` on failure. An RPC error is never reported as "safe".
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"
COINGECKO = "https://api.coingecko.com/api/v3"
UA = "longtail-ledger/0.1 (hackathon build; research use)"
PAUSE = 1.5


def _post_json(url: str, payload: dict, retries: int = 3) -> dict:
    last = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": UA},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503):
                time.sleep(min(60, 5 * 2 ** (attempt - 1)))
                continue
            raise
    raise RuntimeError(f"giving up on {url}: {last}")


def _get_json(url: str, retries: int = 3) -> dict:
    last = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503):
                time.sleep(min(60, 5 * 2 ** (attempt - 1)))
                continue
            raise
    raise RuntimeError(f"giving up on {url}: {last}")


def mint_address(coin_id: str) -> str:
    """On-chain SPL mint for a CoinGecko id, or "" when CoinGecko lists no Solana platform.

    Verified shape: GET /coins/{id} -> {"platforms": {"solana": "<mint>"}, ...}. Some tokens
    are listed with only their wrapped versions (Jupiter reports ethereum + bsc), so an empty
    answer is a normal, reportable outcome rather than an error.
    """
    data = _get_json(
        f"{COINGECKO}/coins/{coin_id}?localization=false&tickers=false&market_data=false"
        "&community_data=false&developer_data=false"
    )
    platforms = data.get("platforms") or {}
    return str(platforms.get("solana") or "")


def parse_mint(account: dict | None) -> dict:
    """Pull the mint fields out of a getAccountInfo jsonParsed response.

    Field names verified against a live mainnet call for the USDC mint:
    result.value.data.parsed.info -> {mintAuthority, freezeAuthority, supply, decimals,
    isInitialized}.
    """
    if not account:
        return {"found": False}
    parsed = ((account.get("data") or {}).get("parsed") or {})
    info = parsed.get("info") or {}
    if parsed.get("type") != "mint" and not info:
        return {"found": False}
    return {
        "found": True,
        "mint_authority": info.get("mintAuthority"),
        "freeze_authority": info.get("freezeAuthority"),
        "supply": info.get("supply"),
        "decimals": info.get("decimals"),
        "is_initialized": info.get("isInitialized"),
    }


def risk_flags(mint_info: dict) -> list[str]:
    """Human-readable risk labels. `unknown` is explicit; silence is not safety."""
    if mint_info.get("error"):
        return ["on-chain check failed"]
    if not mint_info.get("found"):
        return ["no on-chain mint found"]
    flags: list[str] = []
    if mint_info.get("mint_authority"):
        flags.append("mint authority live")
    if mint_info.get("freeze_authority"):
        flags.append("freeze authority live")
    if not flags:
        flags.append("authorities renounced")
    return flags


def account_info(mint: str) -> dict:
    """getAccountInfo for a mint, jsonParsed. Raises on transport failure."""
    resp = _post_json(RPC, {
        "jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
        "params": [mint, {"encoding": "jsonParsed"}],
    })
    if resp.get("error"):
        raise RuntimeError(f"RPC error for {mint}: {resp['error']}")
    return (resp.get("result") or {}).get("value")


def mint_index() -> dict[str, str]:
    """One request: every CoinGecko id that has a Solana platform address.

    Verified live: `/coins/list?include_platform=true` returns ~20k coins, ~6.9k of them with a
    Solana address. Fetching this once replaces one `/coins/{id}` call per traded token, which
    on the free tier is the difference between a run and a wall of 429s.
    """
    data = _get_json(f"{COINGECKO}/coins/list?include_platform=true")
    out: dict[str, str] = {}
    for coin in data:
        addr = (coin.get("platforms") or {}).get("solana")
        if addr:
            out[coin["id"]] = str(addr)
    return out


def annotate(trades: list, pause: float = PAUSE, mints: dict[str, str] | None = None) -> None:
    """Attach on-chain fields to each trade in place.

    Fields set: `mint`, `mint_authority`, `freeze_authority`, `risk`. Any failure leaves the
    values as `unknown` and records the reason in `risk_note`; the backtest result stands,
    the risk column just says it could not be checked.
    """
    if mints is None:
        try:
            mints = mint_index()
        except Exception as exc:  # noqa: BLE001 - the risk column degrades, the run does not
            # Without the index, falling back to one lookup per token is exactly the request
            # storm that caused the failure. Report unknown and stop asking.
            for trade in trades:
                trade.mint = "unknown"
                trade.mint_authority = "unknown"
                trade.freeze_authority = "unknown"
                trade.risk = "unknown"
                trade.risk_note = f"mint index unavailable: {str(exc)[:120]}"
            return
    for trade in trades:
        trade.mint = "unknown"
        trade.mint_authority = "unknown"
        trade.freeze_authority = "unknown"
        trade.risk = "unknown"
        if not trade.risk_note:
            trade.risk_note = ""
        try:
            mint = mints.get(trade.coin_id) or mint_address(trade.coin_id)
            if not mint:
                trade.mint = "none listed"
                trade.risk = "no on-chain mint found"
                continue
            trade.mint = mint
            time.sleep(pause)
            info = parse_mint(account_info(mint))
            trade.mint_authority = info.get("mint_authority") or "none"
            trade.freeze_authority = info.get("freeze_authority") or "none"
            trade.risk = ", ".join(risk_flags(info))
        except Exception as exc:  # noqa: BLE001 - risk column must never kill the run
            trade.risk = "unknown"
            trade.risk_note = str(exc)[:160]
        time.sleep(pause)
