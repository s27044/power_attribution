from __future__ import annotations

import os
import warnings
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from dotenv import load_dotenv
from influxdb_client import InfluxDBClient
from influxdb_client.client.warnings import MissingPivotFunction

warnings.simplefilter("ignore", MissingPivotFunction)
load_dotenv()


@dataclass(frozen=True)
class Endpoint:
    url: str
    org: str
    bucket: str
    token: str


def metrics_endpoint() -> Endpoint:
    return Endpoint(url=os.environ["INFLUX_URL"], org=os.environ["INFLUX_ORG"],
        bucket=os.environ["INFLUX_BUCKET_METRICS"], token=os.environ["INFLUX_TOKEN_METRICS"], )


def pve_endpoint() -> Endpoint:
    return Endpoint(url=os.environ["INFLUX_URL"], org=os.environ["INFLUX_ORG"], bucket=os.environ["INFLUX_BUCKET_PVE"],
        token=os.environ["INFLUX_TOKEN_PVE"], )


DEFAULT_TIMEOUT_MS = 300000


def client(ep: Optional[Endpoint] = None, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> InfluxDBClient:
    ep = ep or metrics_endpoint()
    return InfluxDBClient(url=ep.url, token=ep.token, org=ep.org, timeout=timeout_ms)


def query_df(flux: str, ep: Optional[Endpoint] = None, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> pd.DataFrame:
    """Run a Flux query and return one DataFrame.

    timeout_ms: HTTP read timeout. Defaults to 300 s.
    """
    with client(ep, timeout_ms=timeout_ms) as c:
        tables = c.query_api().query_data_frame(flux)
    if isinstance(tables, list):
        return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame()
    return tables if tables is not None else pd.DataFrame()
