
// ========================================
// WEATHER API BACKEND ENDPOINT
// Requests are routed through the Flask server
// to keep external API credentials secure.
// ========================================
const WEATHER_API_URL = "/api/weather";

const locationInput = document.getElementById("location");
const searchButton = document.getElementById("searchWeather");
const suggestionsBox = document.getElementById("suggestions");

let selectedLocation = null;
let searchTimer = null;
let lastWeatherData = null;

function t(key, fallback) {
    if (window.i18n && typeof window.i18n.t === "function") {
        const val = window.i18n.t(key);
        if (val && val !== key) return val;
    }
    return fallback || key;
}

async function parseWeatherJsonSafe(res) {
    if (window.safeParseJsonResponse) {
        return window.safeParseJsonResponse(res);
    }
    const txt = await res.text();
    try {
        return txt ? JSON.parse(txt) : {};
    } catch {
        return {
            status: "error",
            non_json: true,
            http_status: res.status,
            message: `Server returned HTTP ${res.status} instead of JSON.`
        };
    }
}


// ========================================
// LOCATION SUGGESTIONS
// ========================================

locationInput.addEventListener("input", function () {

    clearTimeout(searchTimer);

    const query = locationInput.value.trim();

    selectedLocation = null;

    suggestionsBox.innerHTML = "";

    if (query.length < 2) {
        return;
    }

    searchTimer = setTimeout(async function () {

        try {

            const url =
                WEATHER_API_URL +
                "/search?q=" +
                encodeURIComponent(query);

            const response = await fetch(url);

            if (!response.ok) {
                return;
            }

            const indiaLocations = await parseWeatherJsonSafe(response);

            suggestionsBox.innerHTML = "";

            if (!Array.isArray(indiaLocations)) {
                return;
            }

            // Show maximum 5 suggestions
            indiaLocations.slice(0, 5).forEach(function (location) {

                const item = document.createElement("div");

                item.className = "suggestion-item";

                item.textContent =
                    "📍 " +
                    location.name +
                    (location.region
                        ? ", " + location.region
                        : "");

                item.addEventListener("click", function () {

                    locationInput.value = location.name;

                    selectedLocation = location;

                    suggestionsBox.innerHTML = "";

                    searchLocation();

                });

                suggestionsBox.appendChild(item);

            });

        }

        catch (error) {

            console.log("Suggestion error:", error);

        }

    }, 300);

});


// ========================================
// SEARCH LOCATION
// ========================================

async function searchLocation() {

    const location = locationInput.value.trim();


    // Empty search
    if (location === "") {

        locationInput.focus();

        return;

    }


    // Loading
    searchButton.disabled = true;

    searchButton.textContent = "⏳";


    suggestionsBox.innerHTML = "";


    try {

        let query;


        // If suggestion was selected
        if (selectedLocation) {

            query =
                selectedLocation.lat +
                "," +
                selectedLocation.lon;

        }

        // Normal typing / Enter search
        else {

            query = location + ", India";

        }


        // ========================================
        // BACKEND WEATHER PROXY
        // ========================================

        const url =
            WEATHER_API_URL +
            "/forecast?q=" +
            encodeURIComponent(query) +
            "&days=5";


        let response = await fetch(url);

        let data = await parseWeatherJsonSafe(response);


        // If response is not ok
        if (!response.ok) {

            console.log("Weather error:", data);

            const headingDesc = document.querySelector(".weather-heading p");
            if (headingDesc) {
                headingDesc.textContent =
                    data.message || "Weather data is not available for this location.";
            }

            return;

        }


        // ========================================
        // UPDATE WEATHER
        // ========================================

        updateWeather(data);

    }


    catch (error) {

        console.error("Weather error:", error);

        const headingDesc = document.querySelector(".weather-heading p");
        if (headingDesc) {
            headingDesc.textContent =
                "Unable to connect to weather service.";
        }

    }


    finally {

        searchButton.disabled = false;

        searchButton.textContent = "🔍";

    }

}


// ========================================
// UPDATE WEATHER
// ========================================

function updateWeather(data) {
    lastWeatherData = data;

    // ========================================
    // LOCATION
    // ========================================

    const locationName = data.location.name;

    const region = data.location.region;

    const placeStr = locationName + (region ? ", " + region : "");
    const currentHeadingEl = document.querySelector(".weather-heading p");
    if (currentHeadingEl) {
        currentHeadingEl.textContent = t("weather_current_in", "Current weather in {0}").replace("{0}", placeStr);
    }


    // ========================================
    // CURRENT TEMPERATURE
    // ========================================

    document.querySelector(".current-main h2").textContent =
        Math.round(data.current.temp_c) + "°C";


    // ========================================
    // CONDITION
    // ========================================

    document.querySelector(".current-main p").textContent =
        data.current.condition.text;

    const lastUpdatedEl = document.getElementById("weatherLastUpdated");
    if (lastUpdatedEl) {
        if (data.current && data.current.last_updated) {
            lastUpdatedEl.textContent = t("weather_last_updated_lbl", "Last updated") + ": " + data.current.last_updated;
            lastUpdatedEl.style.display = "block";
        } else {
            lastUpdatedEl.style.display = "none";
        }
    }


    // ========================================
    // EXACT WEATHERAPI CURRENT ICON
    // ========================================

    const currentIcon =
        document.querySelector(".weather-icon");


    currentIcon.innerHTML = "";


    const currentImage =
        document.createElement("img");


    currentImage.src =
        "https:" + data.current.condition.icon;


    currentImage.alt =
        data.current.condition.text;


    currentImage.title =
        data.current.condition.text;


    currentImage.width = 80;

    currentImage.height = 80;


    currentIcon.appendChild(currentImage);


    // ========================================
    // WEATHER DETAILS
    // ========================================

    const details =
        document.querySelectorAll(".weather-detail strong");


    if (details.length >= 3) {

        // Humidity
        details[0].textContent =
            data.current.humidity + "%";


        // Wind
        details[1].textContent =
            data.current.wind_kph + " km/h";


        // Rain
        details[2].textContent =
            data.current.precip_mm + " mm";

    }


    // ========================================
    // 5 DAY FORECAST
    // ========================================

    const forecastCards =
        document.querySelectorAll(".forecast-card");


    data.forecast.forecastday.forEach(function (day, index) {


        if (!forecastCards[index]) {
            return;
        }


        const card =
            forecastCards[index];


        // Date
        const date =
            new Date(day.date + "T00:00:00");

        const englishShortDays = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
        const dayIdx = date.getDay();
        const shortKey = "weather_day_" + englishShortDays[dayIdx];

        const dayName = t(shortKey, date.toLocaleDateString("en-US", { weekday: "short" }));


        // Day
        card.querySelector("h3").textContent =
            dayName;


        // ========================================
        // EXACT FORECAST ICON
        // ========================================

        const iconContainer =
            card.querySelector(".forecast-icon");


        iconContainer.innerHTML = "";


        const forecastImage =
            document.createElement("img");


        forecastImage.src =
            "https:" + day.day.condition.icon;


        forecastImage.alt =
            day.day.condition.text;


        forecastImage.title =
            day.day.condition.text;


        forecastImage.width = 64;

        forecastImage.height = 64;


        iconContainer.appendChild(forecastImage);


        // ========================================
        // MAX TEMPERATURE
        // ========================================

        card.querySelector("strong").textContent =
            Math.round(day.day.maxtemp_c) + "°C";


        // ========================================
        // MIN TEMPERATURE
        // ========================================

        card.querySelector("p").textContent =
            Math.round(day.day.mintemp_c) + "°C";


        // ========================================
        // RAIN CHANCE
        // ========================================

        card.querySelector("small").textContent =
            "🌧️ " +
            day.day.daily_chance_of_rain +
            "%";

    });


    // ========================================
    // ADDITIONAL INFORMATION
    // ========================================

    const additionalCards =
        document.querySelectorAll(".additional-card");


    if (additionalCards.length >= 4) {


        // Sunrise
        additionalCards[0]
            .querySelector("strong")
            .textContent =
            data.forecast.forecastday[0].astro.sunrise;


        // Sunset
        additionalCards[1]
            .querySelector("strong")
            .textContent =
            data.forecast.forecastday[0].astro.sunset;


        // Pressure
        additionalCards[2]
            .querySelector("strong")
            .textContent =
            data.current.pressure_mb +
            " hPa";


        // Visibility
        additionalCards[3]
            .querySelector("strong")
            .textContent =
            data.current.vis_km +
            " km";

    }


    // ========================================
    // FARMING ADVICE
    // ========================================

    updateFarmingAdvice(data);

}


// ========================================
// FARMING ADVICE
// ========================================

function updateFarmingAdvice(data) {

    const adviceCards =
        document.querySelectorAll(".advice-card");

    if (adviceCards.length < 4) {
        return;
    }

    const tomorrow =
        data.forecast.forecastday[1];

    if (!tomorrow) {
        return;
    }

    const rainChance =
        tomorrow.day.daily_chance_of_rain;

    // ========================================
    // IRRIGATION
    // ========================================

    adviceCards[0]
        .querySelector("p")
        .textContent =
        rainChance >= 50
            ? t("weather_rec_not_recommended", "Not Recommended")
            : t("weather_rec_recommended", "Recommended");

    // ========================================
    // RAIN ALERT
    // ========================================

    adviceCards[1]
        .querySelector("p")
        .textContent =
        rainChance >= 50
            ? t("weather_rain_expected", "Rain expected tomorrow ({0}%)").replace("{0}", rainChance)
            : t("weather_low_rain", "Low chance of rain tomorrow ({0}%)").replace("{0}", rainChance);

    // ========================================
    // CROP PROTECTION
    // ========================================

    adviceCards[2]
        .querySelector("p")
        .textContent =
        rainChance >= 60
            ? t("weather_protect_excess_moisture", "Protect crops from excess moisture.")
            : t("weather_normal_protection", "Normal crop protection recommended.");

    // ========================================
    // FARM ACTIVITY
    // ========================================

    adviceCards[3]
        .querySelector("p")
        .textContent =
        rainChance < 40
            ? t("weather_good_activity", "Good weather for farm activities.")
            : t("weather_avoid_outdoor_rain", "Avoid outdoor activities during rain.");

}

window.addEventListener("languageChanged", function () {
    if (lastWeatherData) {
        updateWeather(lastWeatherData);
    }
});


// ========================================
// SEARCH BUTTON
// ========================================

searchButton.addEventListener(
    "click",
    function () {

        searchLocation();

    }
);


// ========================================
// ENTER KEY
// ========================================

locationInput.addEventListener(
    "keydown",
    function (event) {

        if (event.key === "Enter") {

            event.preventDefault();

            clearTimeout(searchTimer);

            suggestionsBox.innerHTML = "";

            selectedLocation = null;

            searchLocation();

        }

    }
);


// ========================================
// CLICK OUTSIDE
// ========================================

document.addEventListener(
    "click",
    function (event) {

        if (
            !locationInput.contains(event.target) &&
            !suggestionsBox.contains(event.target)
        ) {

            suggestionsBox.innerHTML = "";

        }

    }
);