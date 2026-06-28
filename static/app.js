const map = L.map("map", { preferCanvas: true, zoomControl: true }).setView([39.5, -98.35], 4);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 18,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).addTo(map);

let routeLayer = L.layerGroup().addTo(map);
let skippedLayer = L.layerGroup().addTo(map);
let activeLine = null;

const elements = {
  form: document.querySelector("#routeForm"),
  button: document.querySelector("#calculateButton"),
  status: document.querySelector("#statusPill"),
  area: document.querySelector("#area"),
  minPercent: document.querySelector("#minPercent"),
  maxLegMiles: document.querySelector("#maxLegMiles"),
  startLocation: document.querySelector("#startLocation"),
  visited: document.querySelector("#visitedValue"),
  coverage: document.querySelector("#coverageValue"),
  distance: document.querySelector("#distanceValue"),
  longestLeg: document.querySelector("#longestLegValue"),
  warnings: document.querySelector("#warningList"),
};

function setStatus(label, state = "ready") {
  elements.status.textContent = label;
  elements.status.classList.toggle("is-busy", state === "busy");
  elements.status.classList.toggle("is-error", state === "error");
}

function numberFormatter(value) {
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(value);
}

function milesFormatter(value) {
  return `${numberFormatter(Math.round(value))} mi`;
}

function markerClass(order) {
  const digits = String(order).length;
  if (digits >= 4) {
    return "route-marker digits-4";
  }
  if (digits === 3) {
    return "route-marker digits-3";
  }
  return "route-marker";
}

function stationPopup(station) {
  const location = [station.city, station.state, station.country].filter(Boolean).join(", ");
  const details = [
    location,
    station.street,
    station.facilityName,
    station.stallCount ? `${station.stallCount} stalls` : "",
    station.powerKilowatt ? `${station.powerKilowatt} kW` : "",
    station.distanceFromPreviousMiles ? `${station.distanceFromPreviousMiles} miles from previous stop` : "",
  ].filter(Boolean);

  return `
    <p class="popup-title">#${station.order} ${station.name}</p>
    <p class="popup-meta">${details.join("<br />")}</p>
  `;
}

function drawRoute(result) {
  routeLayer.clearLayers();
  skippedLayer.clearLayers();
  if (activeLine) {
    map.removeLayer(activeLine);
    activeLine = null;
  }

  const start = result.start;
  const travelPath = result.travelPath && result.travelPath.length ? result.travelPath : result.route;
  const markerStops = result.stops && result.stops.length ? result.stops : result.route;
  const linePoints = travelPath.map((point) => [point.latitude, point.longitude]);

  activeLine = L.polyline(linePoints, {
    color: "#d84b2a",
    weight: 3,
    opacity: 0.82,
    lineJoin: "round",
  }).addTo(map);

  L.marker([start.latitude, start.longitude], {
    icon: L.divIcon({
      className: "",
      html: '<div class="start-marker">S</div>',
      iconSize: [32, 32],
      iconAnchor: [16, 16],
    }),
    title: start.label,
  })
    .bindPopup(`<p class="popup-title">Start and end</p><p class="popup-meta">${start.label}</p>`)
    .addTo(routeLayer);

  markerStops.forEach((station) => {
    L.marker([station.latitude, station.longitude], {
      icon: L.divIcon({
        className: "",
        html: `<div class="${markerClass(station.order)}">${station.order}</div>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      }),
      title: `${station.order}. ${station.name}`,
    })
      .bindPopup(stationPopup(station))
      .addTo(routeLayer);
  });

  result.skipped.forEach((station) => {
    L.marker([station.latitude, station.longitude], {
      icon: L.divIcon({
        className: "",
        html: '<div class="skipped-marker"></div>',
        iconSize: [10, 10],
        iconAnchor: [5, 5],
      }),
      title: `Skipped: ${station.name}`,
    })
      .bindPopup(`<p class="popup-title">Skipped</p><p class="popup-meta">${station.name}</p>`)
      .addTo(skippedLayer);
  });

  const bounds = L.latLngBounds(linePoints.length ? linePoints : [[start.latitude, start.longitude]]);
  map.fitBounds(bounds, { paddingTopLeft: [390, 30], paddingBottomRight: [30, 30], maxZoom: 7 });
}

function updateSummary(result) {
  const summary = result.summary;
  elements.visited.textContent = `${numberFormatter(summary.stationsVisited)} / ${numberFormatter(summary.stationsConsidered)}`;
  elements.coverage.textContent = `${summary.coveragePercent}%`;
  elements.distance.textContent = milesFormatter(summary.distanceMiles);
  elements.longestLeg.textContent = milesFormatter(summary.longestLegMiles);

  elements.warnings.innerHTML = "";
  result.warnings.forEach((warning) => {
    const paragraph = document.createElement("p");
    paragraph.textContent = warning;
    elements.warnings.appendChild(paragraph);
  });
}

function formPayload() {
  return {
    minPercent: elements.minPercent.value,
    maxLegMiles: elements.maxLegMiles.value,
    startLocation: elements.startLocation.value,
    area: elements.area.value,
  };
}

async function calculateRoute() {
  elements.button.disabled = true;
  setStatus("Calculating", "busy");

  try {
    const response = await fetch("/api/route", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(formPayload()),
    });

    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || "Route calculation failed");
    }

    drawRoute(result);
    updateSummary(result);
    setStatus(`${result.summary.calculationMs} ms`);
  } catch (error) {
    elements.warnings.innerHTML = `<p>${error.message}</p>`;
    setStatus("Error", "error");
  } finally {
    elements.button.disabled = false;
  }
}

async function loadSummary() {
  const response = await fetch("/api/summary");
  const summary = await response.json();
  const defaults = summary.defaults;

  elements.minPercent.value = defaults.minPercent;
  elements.maxLegMiles.value = defaults.maxLegMiles;
  elements.startLocation.value = defaults.startLocation;

  elements.area.innerHTML = "";
  summary.areas.forEach((area) => {
    const option = document.createElement("option");
    option.value = area.id;
    option.textContent = area.label;
    option.selected = area.id === defaults.area;
    elements.area.appendChild(option);
  });
}

elements.form.addEventListener("submit", (event) => {
  event.preventDefault();
  calculateRoute();
});

loadSummary().then(calculateRoute).catch((error) => {
  elements.warnings.innerHTML = `<p>${error.message}</p>`;
  setStatus("Error", "error");
});