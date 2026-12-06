from __future__ import annotations

from datetime import date

from .base import Context

WMO = {
    0: "Clear",
    1: "Mostly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    80: "Showers",
    81: "Showers",
    82: "Violent showers",
    95: "Thunderstorm",
    96: "Thunderstorm, hail",
    99: "Thunderstorm, hail",
}


def _summary(code: int) -> str:
    return WMO.get(code, f"Code {code}")


def _round(value: object) -> int | None:
    return None if value is None else round(value)


def parse_forecast(payload: dict, label: str) -> dict:
    cur, daily = payload["current"], payload["daily"]
    if not daily["time"]:
        raise RuntimeError("weather forecast had no days")
    days = []
    for i, day in enumerate(daily["time"]):
        days.append(
            {
                "date": day,
                "label": "Today" if i == 0 else date.fromisoformat(day).strftime("%a"),
                "summary": _summary(daily["weather_code"][i]),
                "tmin": _round(daily["temperature_2m_min"][i]),
                "tmax": _round(daily["temperature_2m_max"][i]),
                "rain": _round(daily["precipitation_probability_max"][i]),
                "sunrise": daily["sunrise"][i][11:16],
                "sunset": daily["sunset"][i][11:16],
            }
        )
    return {
        "label": label,
        "current": {
            "temp": _round(cur["temperature_2m"]),
            "summary": _summary(cur["weather_code"]),
        },
        "days": days,
    }


class WeatherSection:
    name = "weather"
    title = "Weather"
    timeout = 15.0

    async def fetch(self, ctx: Context) -> dict:
        store = ctx.store
        latitude = await store.get_setting("weather_lat")
        longitude = await store.get_setting("weather_lon")
        label = await store.get_setting("weather_label", "") or ""
        response = await ctx.http.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,sunrise,sunset",
                "timezone": ctx.settings.timezone,
                "forecast_days": 3,
            },
        )
        response.raise_for_status()
        return parse_forecast(response.json(), label)
