import os
from functools import lru_cache
from typing import Tuple
import pandas as pd
import requests


@lru_cache
def _get_tok_env() -> str:
    em_auth_tok = os.getenv("EM_AUTH")
    if not em_auth_tok:
        raise ValueError("No API token passed and EM_AUTH not set")
    return em_auth_tok

@lru_cache
def _fetch_all_zones(em_auth_tok: str = None) -> dict:
    """Fetches and caches zone metadata from Electricity Maps v3/zones."""
    ELECTRICITY_MAP_ZONES_URL = "https://electricitymap.org"
    try:
        tok = em_auth_tok or _get_tok_env()
        resp = requests.get(
            ELECTRICITY_MAP_ZONES_URL,
            headers={"auth-token": tok},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return {}

@lru_cache
def zone_to_name(zone_key: str, include_country: bool = False, em_auth_tok: str = None) -> str:
    return zone_key
    return _zone_to_name(zone_key, include_country, em_auth_tok).split(" ")[-1]

@lru_cache
def _zone_to_name(zone_key: str, include_country: bool = False, em_auth_tok: str = None) -> str:
    """Converts an Electricity Maps zoneKey (e.g., 'US-FLA-HST') into a human-readable name."""
    FALLBACK_ZONE_NAMES = {
        # US Southeast (Miami, Jacksonville, Atlanta, Knoxville)
        "US-FLA-HST": ("Homestead / Miami, FL", "United States"),
        "US-FLA-FPL": ("Florida Power & Light", "United States"),
        "US-FLA-JEA": ("Jacksonville (JEA), FL", "United States"),
        "US-SE-SOCO": ("Southern Company (Atlanta), GA", "United States"),
        "US-TEN-TVA": ("Tennessee Valley Authority (Knoxville)", "United States"),
        # Central / Northern Europe (Oslo, Paris, Vienna, Zagreb)
        "NO-NO1": ("Southeast Norway (Oslo)", "Norway"),
        "FR": ("France", "France"),
        "AT": ("Austria", "Austria"),
        "HR": ("Croatia", "Croatia"),
    }

    # 1. Check Electricity Maps /v3/zones metadata
    zones_meta = _fetch_all_zones(em_auth_tok=em_auth_tok)
    if zone_key in zones_meta:
        info = zones_meta[zone_key]
        z_name = info.get("zoneName") or zone_key
        c_name = info.get("countryName")
        if include_country and c_name and c_name not in z_name:
            return f"{z_name} ({c_name})"
        return z_name

    # 2. Check local CSV if present
    csv_path = HistoricalFetcher.ELECTRICITY_MAP_CARBON_INTENSITY_FILE.format(zone_key)
    if os.path.exists(csv_path):
        try:
            df_head = pd.read_csv(csv_path, nrows=1)
            if "zone_name" in df_head.columns:
                csv_name = str(df_head["zone_name"].iloc[0])
                if csv_name and csv_name != zone_key:
                    return csv_name
        except Exception:
            pass

    # 3. Fallback lookup
    if zone_key in FALLBACK_ZONE_NAMES:
        z_name, c_name = FALLBACK_ZONE_NAMES[zone_key]
        return f"{z_name} ({c_name})" if include_country else z_name

    # return zone_key.split(" ")[-1]
    return zone_key

@lru_cache
def get_zone(coordinate: Tuple[float, float], em_auth_tok: str = None) -> str:
    ELECTRICITY_MAP_ZONE_URL = "https://api.electricitymaps.com/v5/zone"
    if not em_auth_tok:
        em_auth_tok = _get_tok_env()

    resp = requests.get(
        ELECTRICITY_MAP_ZONE_URL,
        headers={"auth-token": em_auth_tok},
        params={"lat": coordinate[0], "lon": coordinate[1]},
    )
    resp.raise_for_status()
    return resp.json()["zoneKey"]


class HistoricalFetcher:
    ELECTRICITY_MAP_CARBON_INTENSITY_FILE = "data/em_{}-2023-5_minute.csv"
    ELECTRICITY_MAP_PAST_RANGE_URL = "https://api.electricitymaps.com/v5/carbon-intensity/actuals/range"

    def __init__(
        self,
        em_auth_tok: str = None,
        coordinate: Tuple[float, float] = None,
        start_date: str = "2023-01-01T00:00:00Z",
        end_date: str = "2023-12-31T23:55:00Z",
    ):
        if coordinate is None:
            raise ValueError("coordinate must be provided")

        self.em_auth_tok = em_auth_tok or _get_tok_env()
        self.zone_key = get_zone(coordinate=coordinate, em_auth_tok=self.em_auth_tok)
        self.csvfilename = self.ELECTRICITY_MAP_CARBON_INTENSITY_FILE.format(self.zone_key)

        if not os.path.exists(self.csvfilename):
            self._download_past_range(start_date=start_date, end_date=end_date)

        self.data = pd.read_csv(
            self.csvfilename,
            usecols=[0, 1, 2, 3, 4],
            header=0,
            names=["ts", "country", "zone_name", "zone_id", "ci_direct"],
        )
        self.data["ts"] = pd.to_datetime(self.data["ts"])
        self.offset = self.data["ts"].min()
        self.data = self.data.set_index("ts")

    def _download_past_range(self, start_date: str, end_date: str):
        """Fetches 5-minute historical carbon intensity in 10-day chunks and caches to CSV."""
        start_ts = pd.Timestamp(start_date)
        end_ts = pd.Timestamp(end_date)
        chunk_delta = pd.Timedelta(days=10)

        all_rows = []
        curr_start = start_ts
        while curr_start < end_ts:
            curr_end = min(curr_start + chunk_delta, end_ts)
            resp = requests.get(
                self.ELECTRICITY_MAP_PAST_RANGE_URL,
                headers={"auth-token": self.em_auth_tok},
                params={
                    "zone": self.zone_key,
                    "start": curr_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": curr_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "temporalGranularity": "5_minutes",
                },
            )
            resp.raise_for_status()
            data_points = resp.json().get("data", [])

            for entry in data_points:
                all_rows.append(
                    {
                        "ts": entry["datetime"],
                        "country": self.zone_key.split("-")[0],
                        "zone_name": self.zone_key,
                        "zone_id": self.zone_key,
                        "ci_direct": entry["carbonIntensity"],
                    }
                )
            curr_start = curr_end + pd.Timedelta(minutes=5)

        if not all_rows:
            raise ValueError(f"No historical carbon intensity data returned for zone {self.zone_key}")

        os.makedirs(os.path.dirname(self.csvfilename), exist_ok=True)
        pd.DataFrame(all_rows).drop_duplicates(subset=["ts"]).to_csv(self.csvfilename, index=False)

    def fetch(self, sec) -> Tuple[float, pd.Timestamp]:
        """Returns carbon intensity (gCO2/kWh) at offset + sec from Electricity Maps data."""
        ts = self.offset + pd.Timedelta(seconds=sec)
        idx = self.data.index.get_indexer([ts], method="nearest")[0]
        return float(self.data.iloc[idx, 3]), ts


# https://github.com/umassos/CarbonEdge/blob/49ffcff3bd813061593df41a343d5b122d72db82/src/sinfonia/carbonedge_fetcher.py
class RealTimeFetcher:
    ELECTRICITY_MAP_CARBON_INTENSITY_URL = "https://api.electricitymap.org/v3/carbon-intensity/latest"

    def __init__(
        self,
        em_auth_tok: str = None,
        coordinate: Tuple[float, float] = None,
    ):
        self._params = dict()
        if coordinate is not None:
            self._params = {"lat": coordinate[0], "lon": coordinate[1]}

        if not em_auth_tok:
            em_auth_tok = _get_tok_env()

        self._headers = {"auth-token": em_auth_tok}

    def fetch(self) -> float:
        """Returns latest carbon intensity (gCO2/kWh) from Electricity Maps"""
        resp = requests.get(
            self.ELECTRICITY_MAP_CARBON_INTENSITY_URL,
            headers=self._headers,
            params=self._params,
        )

        resp.raise_for_status()

        resp_body = resp.json()
        print(resp_body)
        return resp_body["carbonIntensity"]


if __name__ == "__main__":
    # rtf = RealTimeFetcher(coordinate=(59.913333, 10.738889))

    # res = rtf.fetch()
    # print(res)
    map_coordinates = [
        (59.913333, 10.738889),
        (48.8567, 2.3522),
        (48.2083, 16.3725),
        (45.81305, 15.9775),
    ]
    for coord in map_coordinates:
        print("***")
        print(get_zone(coordinate=coord))

        rtf = RealTimeFetcher(coordinate=coord)

        res = rtf.fetch()
        print(res)
