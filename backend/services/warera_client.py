import json
import time
import sys
import httpx
from config import (
    WARERA_API_KEY, WARERA_API_BASE,
    WARERA_HTTP_TIMEOUT, WARERA_HTTP_RETRIES,
)

# Headers die de WarEra API verwacht
HEADERS = {
    "Content-Type": "application/json",
    "X-API-KEY": WARERA_API_KEY or "",
    "Origin": "https://app.warera.io",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}

# HTTP-statuscodes die tijdelijk kunnen zijn → opnieuw proberen.
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _request_with_retry(method: str, url: str, **kwargs):
    """
    Voert een httpx-request uit met exponentiële backoff op timeouts, connectie-
    fouten en tijdelijke HTTP-statussen (429/5xx). De WarEra API is wisselvallig;
    één hapering hoeft een sync niet meteen te laten falen.
    """
    kwargs.setdefault("timeout", WARERA_HTTP_TIMEOUT)
    last_exc = None
    for attempt in range(WARERA_HTTP_RETRIES + 1):
        try:
            resp = httpx.request(method, url, headers=HEADERS, **kwargs)
            if resp.status_code in _RETRYABLE_STATUS:
                raise httpx.HTTPStatusError(
                    f"tijdelijke status {resp.status_code}", request=resp.request, response=resp
                )
            resp.raise_for_status()
            return resp
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as e:
            # Niet-tijdelijke 4xx (behalve 429) niet opnieuw proberen.
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None \
                    and e.response.status_code not in _RETRYABLE_STATUS:
                raise
            last_exc = e
            if attempt < WARERA_HTTP_RETRIES:
                wait = 2 ** attempt   # 1s, 2s, 4s, ...
                print(f"[WARERA] poging {attempt + 1} mislukt ({e}); opnieuw over {wait}s", file=sys.stderr)
                time.sleep(wait)
    raise last_exc


def trpc_post(procedure: str, input_data: dict) -> dict:
    """
    Stuurt een enkele POST-request naar een tRPC-endpoint.
    Geeft de 'data' uit de response terug.
    """
    url = f"{WARERA_API_BASE}/{procedure}"
    response = _request_with_retry("POST", url, json=input_data)
    result = response.json()

    # tRPC-wrapper: { "result": { "data": <payload> } }
    if "error" in result:
        msg = result["error"].get("json", {}).get("message", "Onbekende API-fout")
        raise ValueError(f"API-fout bij {procedure}: {msg}")

    return result["result"]["data"]


def trpc_batch_post(procedure: str, batch_input: dict) -> list:
    """
    Stuurt een batch POST naar tRPC. batch_input: {"0": input0, "1": input1, ...}
    Geeft een lijst van data-payloads terug (index-aligned met de input).
    """
    url = f"{WARERA_API_BASE}/{procedure}?batch=1"
    response = _request_with_retry("POST", url, json=batch_input, timeout=max(30, WARERA_HTTP_TIMEOUT))
    results = response.json()

    data_list = []
    for item in results:
        if "error" in item:
            # Sla mislukte batch-items over zodat andere items nog verwerkt kunnen worden
            data_list.append(None)
        else:
            data_list.append(item["result"]["data"])
    return data_list


def trpc_get(procedure: str, input_data: dict) -> dict:
    """
    GET-variant: stuurt input als URL-encoded JSON querystring.
    Handig voor endpoints die geen POST accepteren.
    """
    url = f"{WARERA_API_BASE}/{procedure}"
    params = {"input": json.dumps(input_data)}
    response = _request_with_retry("GET", url, params=params)
    result = response.json()

    if "error" in result:
        msg = result["error"].get("json", {}).get("message", "Onbekende API-fout")
        raise ValueError(f"API-fout bij {procedure}: {msg}")

    return result["result"]["data"]
