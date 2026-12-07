"""Nachbau der DEMIS-Schnittstelle für Tests (ohne Netzwerk), nach gematik-Wiki und Profil ProcessNotificationResponseParameters.

Verhalten wird über ``modus`` gesteuert: ok | abgelehnt | zugang | wartung | lesefehler | verbindungsfehler | serverfehler.
"""

from __future__ import annotations

import base64
import json
import urllib.parse

import httpx

from meldeassistent.demis.client import DemisClient, DemisKonfig

TOKEN = "eyJ.test.token"
PDF = b"%PDF-1.4\n% Testquittung\n%%EOF"


def antwort_ok(bundle: dict) -> dict:
    bundle_id = bundle.get("identifier", {}).get("value", "unbekannt")
    return {
        "resourceType": "Parameters",
        "meta": {"profile": ["https://demis.rki.de/fhir/StructureDefinition/ProcessNotificationResponseParameters"]},
        "parameter": [
            {
                "name": "bundle",
                "resource": {
                    "resourceType": "Bundle",
                    "type": "collection",
                    "entry": [
                        {"fullUrl": "https://demis.rki.de/fhir/Composition/q1", "resource": {
                            "resourceType": "Composition", "id": "q1", "status": "final", "title": "Meldevorgangsquittung",
                            "extension": [{"url": "https://demis.rki.de/fhir/StructureDefinition/ReceivedNotificationBundle",
                                           "valueIdentifier": {"system": "https://demis.rki.de/fhir/NamingSystem/NotificationBundleId", "value": bundle_id}}],
                            "section": [
                                {"title": "Zuständiges Gesundheitsamt", "entry": [{"reference": "Organization/1.14.5.11."}]},
                                {"title": "PDF Quittung", "entry": [{"reference": "Binary/pdf1"}]},
                            ]}},
                        {"fullUrl": "https://demis.rki.de/fhir/Organization/1.14.5.11.", "resource": {
                            "resourceType": "Organization", "id": "1.14.5.11.", "name": "Gesundheitsamt Chemnitz",
                            "identifier": [{"system": "https://demis.rki.de/fhir/CodeSystem/reportingSite", "value": "1.14.5.11."}]}},
                        {"fullUrl": "https://demis.rki.de/fhir/Binary/pdf1", "resource": {
                            "resourceType": "Binary", "id": "pdf1", "contentType": "application/pdf", "data": base64.b64encode(PDF).decode()}},
                    ],
                },
            },
            {"name": "operationOutcome", "resource": {"resourceType": "OperationOutcome", "issue": [
                {"severity": "information", "code": "informational", "details": {"text": "All OK"}},
                {"severity": "warning", "code": "informational", "diagnostics": "Testwarnung: bitte beachten"},
            ]}},
        ],
    }


class FakeDemis:
    def __init__(self, modus: str = "ok", ablauf_s: int = 300):
        self.modus = modus
        self.ablauf_s = ablauf_s
        self.token_abrufe: list[dict] = []
        self.meldungen: list[dict] = []
        self.kopfzeilen: list[httpx.Headers] = []
        self.urls: list[str] = []

    def __call__(self, anfrage: httpx.Request) -> httpx.Response:
        self.urls.append(str(anfrage.url))
        if anfrage.url.path.endswith("/protocol/openid-connect/token"):
            form = dict(urllib.parse.parse_qsl(anfrage.content.decode()))
            self.token_abrufe.append(form)
            if form.get("client_id") != "demis-test" or form.get("username") != "test-hosp01":
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": self.ablauf_s, "token_type": "Bearer"})
        if anfrage.url.path.endswith("/$process-notification"):
            self.kopfzeilen.append(anfrage.headers)
            if self.modus == "verbindungsfehler":
                raise httpx.ConnectError("keine Verbindung", request=anfrage)
            if self.modus == "lesefehler":
                self.meldungen.append(json.loads(anfrage.content))
                raise httpx.ReadTimeout("Zeitüberschreitung", request=anfrage)
            if anfrage.headers.get("authorization") != f"Bearer {TOKEN}" or self.modus == "zugang":
                return httpx.Response(403)
            if self.modus == "wartung":
                return httpx.Response(503)
            if self.modus == "serverfehler":
                return httpx.Response(500)
            bundle = json.loads(anfrage.content)
            self.meldungen.append(bundle)
            if self.modus == "abgelehnt":
                return httpx.Response(422, json={"resourceType": "OperationOutcome", "issue": [
                    {"severity": "error", "code": "processing", "diagnostics": "Bundle.entry[0]: Composition.category: max allowed = 0, but found 1",
                     "location": ["Line[23] Col[14]"]}]})
            return httpx.Response(200, json=antwort_ok(bundle))
        return httpx.Response(404)


def demis_client(fake: FakeDemis, **konfig) -> DemisClient:
    k = DemisKonfig(benutzer="test-hosp01", client_id="demis-test", client_secret="geheimes-secret", **konfig)
    return DemisClient(k, client=httpx.Client(transport=httpx.MockTransport(fake)))
