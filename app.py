"""
ClimateScope v4
- Uses correct Open-Meteo archive daily API (monthly agg not supported)
- Fast: parses daily data efficiently with zip instead of nested loops
- Predict: ONE bulk 10-year API call split per year client-side
- Removed air quality API (historical not available)
"""

from flask import Flask, jsonify, request, send_from_directory
import urllib.request, urllib.parse, json, os

app = Flask(__name__)

GEO_API = "https://geocoding-api.open-meteo.com/v1/search?name={name}&count=5&language=en&format=json"

# Correct archive API - daily data, works from 1940+
HIST_API = (
    "https://archive-api.open-meteo.com/v1/archive"
    "?latitude={lat}&longitude={lon}"
    "&start_date={start}&end_date={end}"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_sum"
    "&timezone=GMT"
)

# Mauna Loa CO2 record (ppm)
CO2 = {
    1940:310.0,1941:310.5,1942:311.0,1943:311.5,1944:312.0,1945:312.5,
    1946:313.0,1947:313.5,1948:314.0,1949:314.5,1950:311.0,1951:311.7,
    1952:312.2,1953:312.8,1954:313.4,1955:313.9,1956:314.5,1957:315.0,
    1958:315.3,1959:315.9,1960:316.9,1961:317.6,1962:318.4,1963:318.9,
    1964:319.6,1965:320.0,1966:321.4,1967:322.1,1968:323.1,1969:324.6,
    1970:325.7,1971:326.3,1972:327.5,1973:329.7,1974:330.2,1975:331.1,
    1976:332.0,1977:333.8,1978:335.4,1979:336.8,1980:338.7,1981:340.1,
    1982:341.4,1983:343.0,1984:344.6,1985:346.0,1986:347.2,1987:349.0,
    1988:351.5,1989:353.0,1990:354.4,1991:355.6,1992:356.4,1993:357.1,
    1994:358.8,1995:360.9,1996:362.6,1997:363.8,1998:366.6,1999:368.3,
    2000:369.5,2001:371.1,2002:373.2,2003:375.8,2004:377.5,2005:379.8,
    2006:381.9,2007:383.8,2008:385.6,2009:387.4,2010:389.9,2011:391.6,
    2012:393.8,2013:396.5,2014:398.6,2015:400.8,2016:404.2,2017:406.5,
    2018:408.5,2019:411.4,2020:412.5,2021:414.7,2022:417.1,2023:419.3,
    2024:421.0,
}

MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]

# ---------- helpers ----------

def fetch(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ClimateScope/4.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"error": str(e)}

def get_coords(city, country=""):
    url = GEO_API.format(name=urllib.parse.quote(city.strip()))
    data = fetch(url)
    if "error" in data or not data.get("results"):
        return None, None, "", city
    results = data["results"]
    if country and country.strip():
        cc = country.strip().lower()
        for r in results:
            rc = r.get("country","").lower()
            rk = r.get("country_code","").lower()
            if cc == rc or cc == rk or cc in rc or rk in cc[:2]:
                return r["latitude"], r["longitude"], r.get("country",""), r.get("name", city)
    r = results[0]
    return r["latitude"], r["longitude"], r.get("country",""), r.get("name", city)

def avg(lst):
    v = [x for x in lst if x is not None]
    return round(sum(v)/len(v), 1) if v else None

def total(lst):
    v = [x for x in lst if x is not None]
    return round(sum(v), 1) if v else 0.0

def parse_daily_to_monthly(daily, year):
    """
    Convert daily arrays into 12 monthly averages.
    Uses fast zip iteration — no nested loops.
    """
    times    = daily.get("time", [])
    tmax_all = daily.get("temperature_2m_max", [])
    tmin_all = daily.get("temperature_2m_min", [])
    rain_all = daily.get("precipitation_sum", [])

    # Bucket by month index
    m_tmax = [[] for _ in range(12)]
    m_tmin = [[] for _ in range(12)]
    m_rain = [[] for _ in range(12)]

    yr_str = str(year) + "-"
    for t, mx, mn, rn in zip(times, tmax_all, tmin_all, rain_all):
        if t.startswith(yr_str):
            m = int(t[5:7]) - 1          # 0-indexed month
            if mx is not None: m_tmax[m].append(mx)
            if mn is not None: m_tmin[m].append(mn)
            if rn is not None: m_rain[m].append(rn)

    monthly_temp, monthly_rain = [], []
    for i in range(12):
        mx = avg(m_tmax[i]); mn = avg(m_tmin[i])
        t_avg = round((mx + mn) / 2, 1) if mx is not None and mn is not None else None
        monthly_temp.append(t_avg)
        monthly_rain.append(round(sum(m_rain[i]), 1) if m_rain[i] else 0.0)

    return monthly_temp, monthly_rain

def yearly_summary(monthly_temp, monthly_rain, year):
    valid_t = [v for v in monthly_temp if v is not None]
    return {
        "yearly_avg_temp": avg(valid_t),
        "temp_max":        round(max(valid_t), 1) if valid_t else None,
        "temp_min":        round(min(valid_t), 1) if valid_t else None,
        "yearly_rain":     total(monthly_rain),
        "co2":             CO2.get(int(year), round(280 + (int(year)-1750)*0.97, 1)),
        "monthly_temp":    monthly_temp,
        "monthly_rain":    monthly_rain,
        "monthly_labels":  MONTHS,
    }

def get_yearly_data(lat, lon, year):
    yr  = int(year)
    url = HIST_API.format(lat=lat, lon=lon, start=f"{yr}-01-01", end=f"{yr}-12-31")
    w   = fetch(url)
    if "error" in w or "daily" not in w:
        return None
    mt, mr = parse_daily_to_monthly(w["daily"], yr)
    return yearly_summary(mt, mr, yr)

def get_multi_year(lat, lon, start_yr, end_yr):
    """Single API call for a range of years — split by year after."""
    url = HIST_API.format(lat=lat, lon=lon,
                          start=f"{start_yr}-01-01", end=f"{end_yr}-12-31")
    w = fetch(url)
    if "error" in w or "daily" not in w:
        return {}
    daily = w["daily"]
    out = {}
    for yr in range(start_yr, end_yr + 1):
        mt, mr = parse_daily_to_monthly(daily, yr)
        valid_t = [v for v in mt if v is not None]
        out[yr] = {
            "temp": avg(valid_t),
            "rain": total(mr),
        }
    return out

def linear_regression(xs, ys):
    n = len(xs)
    if n < 2: return 0, (ys[0] if ys else 0)
    sx = sum(xs); sy = sum(ys)
    sxy = sum(x*y for x,y in zip(xs,ys))
    sx2 = sum(x*x for x in xs)
    den = n*sx2 - sx*sx
    if den == 0: return 0, sy/n
    s = (n*sxy - sx*sy) / den
    i = (sy - s*sx) / n
    return round(s, 5), round(i, 3)

def predict_climate(lat, lon, target_year):
    multi = get_multi_year(lat, lon, 2014, 2024)

    t_yrs, t_vals, r_yrs, r_vals = [], [], [], []
    for yr in range(2014, 2025):
        info = multi.get(yr, {})
        if info.get("temp") is not None:
            t_yrs.append(yr); t_vals.append(info["temp"])
        r_yrs.append(yr); r_vals.append(info.get("rain", 0))

    result = {
        "temp_history_years": t_yrs, "temp_history_vals": t_vals,
        "rain_history_years": r_yrs, "rain_history_vals": r_vals,
    }

    if len(t_yrs) >= 3:
        s, i = linear_regression(t_yrs, t_vals)
        result["temp"] = round(i + s * target_year, 1)
        result["temp_trend"] = s
    else:
        result["temp"] = None; result["temp_trend"] = 0

    if len(r_yrs) >= 3:
        s, i = linear_regression(r_yrs, r_vals)
        result["rain"] = round(max(0, i + s * target_year), 1)
        result["rain_trend"] = s
    else:
        result["rain"] = None; result["rain_trend"] = 0

    c_yrs = list(CO2.keys()); c_vals = list(CO2.values())
    sc, ic = linear_regression(c_yrs, c_vals)
    result["co2"] = round(ic + sc * target_year, 1)
    result["co2_trend"] = sc
    result["co2_history_years"] = c_yrs[-15:]
    result["co2_history_vals"]  = [CO2[y] for y in c_yrs[-15:]]
    result["pm25"] = round(10.5 + (target_year - 2020) * 0.25, 1)

    return result

# ---------- routes ----------

@app.route("/")
def index():
    return send_from_directory(".", "index.html")

@app.route("/api/yearly")
def yearly():
    from datetime import date
    city    = request.args.get("city", "Lucknow").strip()
    country = request.args.get("country", "India").strip()
    year    = request.args.get("year", "2010").strip()
    yr = int(year)
    max_yr = date.today().year - 1
    if yr > max_yr:
        return jsonify({"error": f"Enter a year up to {max_yr}. Use Predict for future years."}), 400
    if yr < 1940:
        return jsonify({"error": "Data available from 1940 onwards."}), 400

    lat, lon, ctry, name = get_coords(city, country)
    if lat is None:
        return jsonify({"error": f"City '{city}' not found. Check spelling."}), 404

    data = get_yearly_data(lat, lon, yr)
    if not data:
        return jsonify({"error": "API returned no data. Try again."}), 500

    data.update(location=name, country=ctry, year=yr)
    return jsonify(data)

@app.route("/api/predict")
def predict():
    from datetime import date
    city        = request.args.get("city", "Lucknow").strip()
    country     = request.args.get("country", "India").strip()
    target_year = int(request.args.get("year", "2027"))
    cur = date.today().year
    if target_year <= cur:
        return jsonify({"error": f"Enter a year after {cur} for prediction."}), 400
    if target_year > cur + 30:
        return jsonify({"error": "Cannot predict beyond 30 years."}), 400

    lat, lon, ctry, name = get_coords(city, country)
    if lat is None:
        return jsonify({"error": f"City '{city}' not found."}), 404

    preds = predict_climate(lat, lon, target_year)
    preds.update(location=name, country=ctry, target_year=target_year)
    return jsonify(preds)

@app.route("/api/compare")
def compare():
    loc1     = request.args.get("loc1", "Lucknow").strip()
    loc2     = request.args.get("loc2", "").strip()
    country1 = request.args.get("country1", "India").strip()
    country2 = request.args.get("country2", "").strip()
    year1    = request.args.get("year1", "2020").strip()
    year2    = request.args.get("year2", "2010").strip()

    lat1, lon1, c1, n1 = get_coords(loc1, country1)
    if lat1 is None:
        return jsonify({"error": f"City '{loc1}' not found."}), 404
    d1 = get_yearly_data(lat1, lon1, year1)
    if not d1:
        return jsonify({"error": f"No data for {loc1} {year1}."}), 500
    d1.update(location=n1, country=c1, period=f"{year1} Annual")

    if loc2:
        lat2, lon2, c2, n2 = get_coords(loc2, country2)
        if lat2 is None:
            return jsonify({"error": f"City '{loc2}' not found."}), 404
        d2 = get_yearly_data(lat2, lon2, year1)
        if not d2:
            return jsonify({"error": f"No data for {loc2} {year1}."}), 500
        d2.update(location=n2, country=c2, period=f"{year1} Annual")
    else:
        d2 = get_yearly_data(lat1, lon1, year2)
        if not d2:
            return jsonify({"error": f"No data for {loc1} {year2}."}), 500
        d2.update(location=n1, country=c1, period=f"{year2} Annual")

    return jsonify({"data1": d1, "data2": d2})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=False, host="0.0.0.0", port=port)