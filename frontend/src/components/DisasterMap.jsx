import React, { useEffect, useRef } from 'react'
import L from 'leaflet'

// The map is the one place rich, semantic color lives in ResQGrid:
// shelter markers, SOS pins and hazard areas keep their hues here,
// toned to sit inside the ink palette. The chrome around it stays neutral.
const SOS_PIN_COLOR = '#dc2626'
const HAZARD_AREA_COLOR = '#b45309'

// Render untrusted server strings strictly via textContent so Leaflet never
// parses HTML/script payloads inside popup containers.
export function createPopupNode(text) {
  const el = document.createElement('span')
  el.textContent = text == null ? '' : String(text)
  return el
}

export default function DisasterMap({ shelters = [], sosList = [], alerts = [] }) {
  const ref = useRef(null)
  const mapRef = useRef(null)

  useEffect(() => {
    if (!ref.current) return
    if (!mapRef.current) {
      mapRef.current = L.map(ref.current).setView([20.5937, 78.9629], 5)
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '© OpenStreetMap',
      }).addTo(mapRef.current)
      setTimeout(() => mapRef.current.invalidateSize(), 200)
    }
    const map = mapRef.current
    // clear non-tile layers
    map.eachLayer((l) => {
      if (!(l instanceof L.TileLayer)) map.removeLayer(l)
    })
    shelters.forEach((s) =>
      L.marker([s.latitude, s.longitude])
        .addTo(map)
        .bindPopup(
          createPopupNode(`Shelter: ${s.name ?? ''} (${s.occupancy ?? 0}/${s.capacity ?? 0})`),
        ),
    )
    // Clustered incidents: duplicates are linked to a parent incident on
    // the server and are not drawn as separate pins. The parent pin grows
    // slightly and reports the cluster size in its popup.
    sosList
      .filter((t) => !t.parent_incident_id)
      .forEach((t) => {
        const reports = (t.duplicate_count || 0) + 1
        L.circleMarker([t.latitude, t.longitude], {
          color: SOS_PIN_COLOR,
          radius: 8 + Math.min(t.duplicate_count || 0, 6),
        })
          .addTo(map)
          .bindPopup(
            createPopupNode(
              `SOS ${t.category ?? ''} — ${t.severity ?? ''}` +
                (reports > 1 ? ` · ${reports} reports in this cluster` : '') +
                (t.assigned_unit ? ` · Unit ${t.assigned_unit}` : ''),
            ),
          )
      })
    alerts.forEach((a) => {
      if (a.latitude)
        L.circle([a.latitude, a.longitude], {
          radius: (a.radius_km || 10) * 1000,
          color: HAZARD_AREA_COLOR,
        })
          .addTo(map)
          .bindPopup(createPopupNode(a.title ?? ''))
    })
  }, [shelters, sosList, alerts])

  return (
    <div
      ref={ref}
      style={{ height: 400 }}
      className="overflow-hidden rounded-card border border-ink-hairline shadow-card"
    />
  )
}
