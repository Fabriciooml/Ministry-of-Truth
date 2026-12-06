import httpx
import respx

from ministry_of_truth.sections.weather import WeatherSection, parse_forecast

PAYLOAD = {
    "current": {"temperature_2m": 24.6, "weather_code": 2},
    "daily": {
        "time": ["2026-11-27", "2026-11-28"],
        "weather_code": [63, 0],
        "temperature_2m_max": [28.4, 30.1],
        "temperature_2m_min": [18.2, 17.9],
        "precipitation_probability_max": [80, 5],
        "sunrise": ["2026-11-27T05:32", "2026-11-28T05:32"],
        "sunset": ["2026-11-27T18:01", "2026-11-28T18:02"],
    },
}


def test_parse_forecast():
    out = parse_forecast(PAYLOAD, "Belo Horizonte")
    assert out["label"] == "Belo Horizonte"
    assert out["current"] == {"temp": 25, "summary": "Partly cloudy"}
    assert out["days"][0] == {
        "date": "2026-11-27",
        "label": "Today",
        "summary": "Rain",
        "tmin": 18,
        "tmax": 28,
        "rain": 80,
        "sunrise": "05:32",
        "sunset": "18:01",
    }
    assert out["days"][1]["summary"] == "Clear" and out["days"][1]["label"] == "Sat"


@respx.mock
async def test_fetch_uses_stored_location(ctx):
    await ctx.store.set_setting("weather_lat", "-19.9")
    await ctx.store.set_setting("weather_lon", "-43.9")
    await ctx.store.set_setting("weather_label", "BH")
    route = respx.get("https://api.open-meteo.com/v1/forecast").mock(
        return_value=httpx.Response(200, json=PAYLOAD)
    )
    data = await WeatherSection().fetch(ctx)
    assert data["label"] == "BH"
    params = route.calls[0].request.url.params
    assert params["latitude"] == "-19.9" and params["timezone"] == "America/Sao_Paulo"
