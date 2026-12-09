#!/usr/bin/env python3
"""End-to-end tests of examples/mounted: an API under a path prefix and a page at the root, on a real socket.

    python3 tests/mounted_e2e.py                    # builds with scripts/build.sh
    BIN=build/mounted python3 tests/mounted_e2e.py

Two copies run: one mounted at `/api` and one at the root. What is held (`docs/design.md` section 14): under the prefix the API answers,
its own refusals included (404, 405, 422); a path outside it, the same path without the prefix, `/apix/...` and `/api` itself are answered
by the application, not the layer; the document says `servers: [{"url": "/api"}]`, is valid OpenAPI 3.1, and every answer of the API
conforms to it, which Schemathesis also checks from the document alone; the copy at the root is as an API that was never mounted.
An `OPTIONS` (section 16) to a path the API has is the layer's 204 with `Allow` and no CORS header, except on `/items`, which declares its
own and answers it with its CORS policy; outside the prefix it is the application's. `POST /items/{id}:archive` (section 19) is a parameter
that is part of a segment: it claims `/items/1:archive` from `/items/{id}`, though declared after it, so `GET /items/1:archive` is a 405
with `Allow: POST, OPTIONS`; `/items/1%3Aarchive` is `getItem`'s, with an `id` of `1:archive` that its schema refuses. `GET /docs` (section 20)
is the page that shows the document: HTML, every operation on it, its tags balanced, its link to the document resolving, and nothing loaded
from anywhere; it is not in the document.
"""
import html.parser
import http.client
import urllib.parse
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest

import jsonschema
from openapi_spec_validator import validate as validate_openapi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("BIN")
PROCS = []
MOUNTED = ROOT_PORT = None
DOC = None


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(*prefix):
    port = free_port()
    proc = subprocess.Popen([BIN, str(port), *prefix], stderr=subprocess.PIPE)
    assert proc.stderr.readline().decode().strip() == "listening on %d" % port
    PROCS.append(proc)
    return port


def setUpModule():
    global BIN, MOUNTED, ROOT_PORT, DOC
    if not BIN:
        BIN = os.path.join(tempfile.mkdtemp(prefix="mounted-"), "mounted")
        subprocess.run([os.path.join(ROOT, "scripts", "build.sh"), os.path.join(ROOT, "examples", "mounted", "mounted.cho"), BIN], check=True)
    MOUNTED = start("/api")
    ROOT_PORT = start()
    DOC = json.loads(call(MOUNTED, "GET", "/api/openapi.json")[2])


def tearDownModule():
    for p in PROCS:
        p.kill()


def call(port, method, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, r, body


def conforms(path, status, r, body, method="GET"):
    """An answer of the API is one its document declares for that operation and status, with a body its schema accepts."""
    rel = path.split("?")[0][len("/api"):]
    template = rel
    if rel == "/items/latest":
        template = rel
    elif rel.startswith("/items/"):
        template = "/items/{id}:archive" if method == "POST" else "/items/{id}"
    responses = DOC["paths"][template][method.lower()]["responses"]
    assert str(status) in responses, (path, status, "is not a status the document declares")
    declared = responses[str(status)]
    if "$ref" in declared:
        declared = DOC["components"]["responses"][declared["$ref"].split("/")[-1]]
    (media, content), = declared["content"].items()
    assert r.getheader("Content-Type") == media, (path, r.getheader("Content-Type"), media)
    schema = dict(content["schema"], components=DOC["components"])
    jsonschema.validate(json.loads(body), schema)


class UnderThePrefix(unittest.TestCase):
    def test_the_api_answers_under_its_prefix(self):
        for path, status in [("/api/health", 200), ("/api/items", 200), ("/api/items?limit=2", 200), ("/api/items/3", 200),
                             ("/api/items/%33", 200), ("/api/items/7", 404), ("/api/items?limit=0", 422), ("/api/items/0", 422),
                             ("/api/items/abc", 422), ("/api/items?nope=1", 422)]:
            got, r, body = call(MOUNTED, "GET", path)
            self.assertEqual(got, status, path)
            conforms(path, got, r, body)
        self.assertEqual(json.loads(call(MOUNTED, "GET", "/api/items?limit=2")[2]),
                         {"items": [{"id": 1, "name": "one"}, {"id": 2, "name": "two"}]})
        self.assertEqual(json.loads(call(MOUNTED, "GET", "/api/items/3")[2]), {"id": 3, "name": "three"})

    def test_a_parameter_that_is_part_of_a_segment(self):
        for port, prefix in [(MOUNTED, "/api"), (ROOT_PORT, "")]:
            for method, path, status in [("POST", "/items/2:archive", 200), ("POST", "/items/%32:archive", 200), ("POST", "/items/7:archive", 404),
                                         ("POST", "/items/0:archive", 422), ("POST", "/items/x:archive", 422), ("GET", "/items/2", 200),
                                         ("GET", "/items/2%3Aarchive", 422)]:
                got, r, body = call(port, method, prefix + path)
                self.assertEqual(got, status, (prefix, method, path))
                conforms("/api" + path, got, r, body, method)
            self.assertEqual(json.loads(call(port, "POST", prefix + "/items/2:archive")[2]), {"id": 2, "name": "two"})
            # the narrow route claims the path: GET is not one of its methods
            status, r, body = call(port, "GET", prefix + "/items/2:archive")
            self.assertEqual((status, r.getheader("Allow")), (405, "POST, OPTIONS"))
            # `getItem` takes a value with a `:` whole when no narrow route claims it, and its schema refuses it
            status, r, body = call(port, "GET", prefix + "/items/2:other")
            self.assertEqual([(e["pointer"], e["code"]) for e in json.loads(body)["errors"]], [("/path/id", "type")])
            # `%3A` is not the `:` of the template: the bare route, whose value is judged decoded, and POST is not one of its methods
            status, r, body = call(port, "POST", prefix + "/items/2%3Aarchive")
            self.assertEqual((status, r.getheader("Allow")), (405, "GET, OPTIONS"))
            # no value, a `/` in the value, a suffix that is not the template's: no route
            # (`/items/:archive` and `/items/2:archived` are `getItem`'s path, so POST is its 405)
            self.assertEqual(call(port, "POST", prefix + "/items/:archive")[0], 405)
            self.assertEqual(call(port, "POST", prefix + "/items/2:archived")[0], 405)
            self.assertEqual(call(port, "POST", prefix + "/items/a/b:archive")[0], 404)
            # the layer's 204 lists what is routed for the path
            status, r, body = call(port, "OPTIONS", prefix + "/items/2:archive")
            self.assertEqual((status, r.getheader("Allow")), (204, "POST, OPTIONS"))
        self.assertEqual(DOC["paths"]["/items/{id}:archive"]["post"]["operationId"], "archiveItem")
        self.assertEqual(DOC["paths"]["/items/{id}:archive"]["parameters"][0]["name"], "id")

    def test_a_literal_segment_wins_over_a_parameter(self):
        for port, prefix in [(MOUNTED, "/api"), (ROOT_PORT, "")]:
            status, r, body = call(port, "POST", prefix + "/items/latest")
            self.assertEqual((status, json.loads(body)), (200, {"id": 3, "name": "three"}))
            conforms("/api/items/latest", status, r, body, "POST")
            # `/items/latest` is its own template's path: GET is a 405 that lists its methods, not `getItem` refusing `id` `latest`
            status, r, body = call(port, "GET", prefix + "/items/latest")
            self.assertEqual((status, r.getheader("Allow")), (405, "POST, OPTIONS"))
            status, r, body = call(port, "OPTIONS", prefix + "/items/latest")
            self.assertEqual((status, r.getheader("Allow")), (204, "POST, OPTIONS"))
            # every other value is still `getItem`'s
            self.assertEqual(call(port, "GET", prefix + "/items/3")[0], 200)
            self.assertEqual(call(port, "POST", prefix + "/items/3")[0], 405)

    def test_the_layer_answers_its_own_refusals_under_the_prefix(self):
        status, r, body = call(MOUNTED, "GET", "/api/nope")
        self.assertEqual((status, r.getheader("Content-Type")), (404, "application/problem+json"))
        self.assertEqual(json.loads(body)["detail"], "no such route")
        status, r, body = call(MOUNTED, "GET", "/api/")
        self.assertEqual((status, r.getheader("Content-Type")), (404, "application/problem+json"))
        status, r, body = call(MOUNTED, "POST", "/api/items")
        self.assertEqual((status, r.getheader("Allow")), (405, "GET, OPTIONS"))
        status, r, body = call(MOUNTED, "GET", "/api/items?limit=101")
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(body)["errors"][0]["pointer"], "/query/limit")

    def test_a_path_outside_the_prefix_is_the_applications(self):
        status, r, body = call(MOUNTED, "GET", "/")
        self.assertEqual((status, r.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn(b"not the API", body)
        for method, path in [("GET", "/items"), ("GET", "/items/3"), ("GET", "/health"), ("GET", "/apix/items"), ("GET", "/api"),
                             ("GET", "/api?limit=0"), ("GET", "/%61pi/items"), ("GET", "/openapi.json"), ("POST", "/items")]:
            status, r, body = call(MOUNTED, method, path)
            self.assertEqual((status, r.getheader("Content-Type"), body), (404, "text/plain; charset=utf-8", b"no such file\n"), (method, path))


def headers(r):
    return {k.lower(): v for k, v in r.getheaders()}


class Options(unittest.TestCase):
    def test_the_layer_answers_options_with_allow_and_nothing_else(self):
        for port, prefix in [(MOUNTED, "/api"), (ROOT_PORT, "")]:
            for path, allow in [("/health", "GET, OPTIONS"), ("/items/3", "GET, OPTIONS"), ("/items/abc", "GET, OPTIONS")]:
                status, r, body = call(port, "OPTIONS", prefix + path)
                self.assertEqual((status, body), (204, b""), path)
                self.assertEqual(headers(r), {"allow": allow, "connection": "keep-alive"}, path)

    def test_an_options_the_application_declared_is_its_own(self):
        for port, prefix in [(MOUNTED, "/api"), (ROOT_PORT, "")]:
            status, r, body = call(port, "OPTIONS", prefix + "/items")
            self.assertEqual((status, body), (204, b""))
            self.assertEqual(headers(r), {"allow": "GET, OPTIONS", "access-control-allow-origin": "*",
                                          "access-control-allow-methods": "GET", "connection": "keep-alive"})
        declared = DOC["paths"]["/items"]["options"]
        self.assertEqual(declared["operationId"], "itemsOptions")
        self.assertIn("Access-Control-Allow-Origin", declared["responses"]["204"]["headers"])
        # The layer's own is not an operation: no other path documents `options`.
        self.assertEqual([p for p in DOC["paths"] if "options" in DOC["paths"][p]], ["/items"])

    def test_no_route_and_a_path_outside_the_prefix(self):
        status, r, body = call(MOUNTED, "OPTIONS", "/api/nope")
        self.assertEqual((status, r.getheader("Content-Type")), (404, "application/problem+json"))
        for path in ["/items", "/api", "*"]:
            status, r, body = call(MOUNTED, "OPTIONS", path)
            self.assertEqual((status, body), (404, b"no such file\n"), path)
        self.assertEqual(call(ROOT_PORT, "OPTIONS", "*")[0], 404)
        status, r, body = call(MOUNTED, "HEAD", "/api/health")
        self.assertEqual((status, r.getheader("Allow")), (405, "GET, OPTIONS"))


class TheDocument(unittest.TestCase):
    def test_it_names_the_prefix_as_its_server_and_is_valid_openapi_3_1(self):
        self.assertEqual(DOC["servers"], [{"url": "/api"}])
        self.assertEqual(sorted(DOC["paths"]), ["/health", "/items", "/items/latest", "/items/{id}", "/items/{id}:archive"])
        validate_openapi(DOC)

    def test_generated_requests_from_the_document_get_conforming_answers(self):
        # Schemathesis resolves the relative server URL against where the document was read, so it sends `/api/items/...`.
        run = subprocess.run(
            [sys.executable, "-m", "schemathesis.cli", "run", "http://127.0.0.1:%d/api/openapi.json" % MOUNTED,
             "--checks", "all", "--max-examples", os.environ.get("EXAMPLES", "60"), "--no-color"],
            capture_output=True, text=True, env=dict(os.environ, SCHEMATHESIS_HOOKS=""), timeout=600)
        sys.stdout.write(run.stdout[-2000:])
        self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-1500:])


VOID = {"meta", "input", "br", "hr", "img", "link", "source", "area", "base", "col", "embed", "track", "wbr"}


class Balance(html.parser.HTMLParser):
    """Every element that is not void is closed, in order; the ids, the links and anything that would load are collected."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open, self.bad, self.ids, self.hrefs, self.loads = [], [], [], [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if "href" in a:
            self.hrefs.append(a["href"])
        if "src" in a or tag == "link":
            self.loads.append((tag, a))
        if tag not in VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.bad.append(tag)


class ThePage(unittest.TestCase):
    def page(self, port, path):
        status, r, body = call(port, "GET", path)
        self.assertEqual((status, r.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        p = Balance()
        p.feed(body.decode("utf-8"))
        p.close()
        self.assertEqual((p.open, p.bad, p.loads), ([], [], []))
        return body.decode("utf-8"), p

    def test_it_shows_every_operation_and_links_to_the_document(self):
        text, p = self.page(MOUNTED, "/api/docs")
        ops = sorted(o["operationId"] for item in DOC["paths"].values() for m, o in item.items() if isinstance(o, dict) and "operationId" in o)
        self.assertEqual(len(ops), 6)
        self.assertEqual(sorted(i[3:] for i in p.ids if i.startswith("op-")), ops)
        self.assertEqual(sorted(i[7:] for i in p.ids if i.startswith("schema-")), sorted(DOC["components"]["schemas"]))
        self.assertIn('<main data-base="/api">', text)
        self.assertIn("<title>Items API</title>", text)
        for href in p.hrefs:
            if not href.startswith("#"):
                target = urllib.parse.urljoin("/api/docs", href)
                self.assertEqual(target, "/api/openapi.json")
                self.assertEqual(json.loads(call(MOUNTED, "GET", target)[2]), DOC)
            else:
                self.assertIn(urllib.parse.unquote(href[1:]), p.ids)

    def test_it_is_not_in_the_document_and_is_at_the_root_too(self):
        self.assertNotIn("/docs", DOC["paths"])
        text, p = self.page(ROOT_PORT, "/docs")
        self.assertIn('<main data-base="">', text)
        self.assertEqual(call(MOUNTED, "GET", "/docs")[0], 404)
        self.assertEqual(call(MOUNTED, "POST", "/api/docs")[0], 405)


class AtTheRoot(unittest.TestCase):
    def test_an_api_not_mounted_is_the_whole_server(self):
        doc = json.loads(call(ROOT_PORT, "GET", "/openapi.json")[2])
        self.assertNotIn("servers", doc)
        self.assertEqual(dict(doc, servers=[{"url": "/api"}]), DOC)
        self.assertEqual(call(ROOT_PORT, "GET", "/items/3")[0], 200)
        status, r, body = call(ROOT_PORT, "GET", "/")
        self.assertEqual((status, r.getheader("Content-Type")), (404, "application/problem+json"))
        self.assertEqual(call(ROOT_PORT, "GET", "/api/items")[0], 404)


class Refused(unittest.TestCase):
    def test_a_prefix_mount_does_not_take_stops_the_start(self):
        for prefix in ["/api/", "api", "/a b", "/a/../b"]:
            run = subprocess.run([BIN, str(free_port()), prefix], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 2, prefix)
            self.assertEqual(run.stderr, b"", prefix)


if __name__ == "__main__":
    unittest.main(verbosity=2)
