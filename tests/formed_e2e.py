#!/usr/bin/env python3
"""End-to-end tests of examples/formed: an API whose refusals, a request body's included, are in its own error shape, on a real socket.

    python3 tests/formed_e2e.py                    # builds with scripts/build.sh
    BIN=build/formed python3 tests/formed_e2e.py

Two copies run: one with the API's error form (`formed <port>`) and one without (`formed <port> plain`). What is held (`docs/design.md`
section 15): with the form, a body that is not JSON (400), a body with several errors (422, each with its JSON Pointer), a wrong
`Content-Type` (415) and a bad path parameter (422) are all `{"error":{"status":..,"message":..,"details":[..]}}`, a parameter refusal and
a body refusal of one operation in one shape; without it, the same requests are `application/problem+json`, byte for byte what
`examples/users` answers; every answer conforms to the document its copy serves, which describes the form's shape for each refusal it
declares (and the problem response without one); both documents are valid OpenAPI 3.1, and Schemathesis passes against each.
`GET /notes/{id}` reads two cookies (section 17): `session`, required, and `theme`, `light` by default; a missing, repeated or bad one is
the operation's 422 at `/cookie/<name>`, in the form or as problem+json; other cookies and pieces that are no cookie are ignored.
"""
import copy
import http.client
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
FORMED = PLAIN = None
DOCS = {}

JSON = "application/json"
BAD_JSON = b'{"text":'
SEVERAL = b'{"text":"","tags":["","b","c","d"],"x":1}'
SEVERAL_POINTERS = ["/text", "/tags", "/tags/0", "/x"]
SEVERAL_ISSUES = ["is too short", "has too many items", "is too short", "is not a known field"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(*mode):
    port = free_port()
    proc = subprocess.Popen([BIN, str(port), *mode], stderr=subprocess.PIPE)
    assert proc.stderr.readline().decode().strip() == "listening on %d" % port
    PROCS.append(proc)
    return port


def setUpModule():
    global BIN, FORMED, PLAIN
    if not BIN:
        BIN = os.path.join(tempfile.mkdtemp(prefix="formed-"), "formed")
        subprocess.run([os.path.join(ROOT, "scripts", "build.sh"), os.path.join(ROOT, "examples", "formed", "formed.cho"), BIN], check=True)
    FORMED = start()
    PLAIN = start("plain")
    for port in (FORMED, PLAIN):
        DOCS[port] = json.loads(call(port, "GET", "/openapi.json")[2])


def tearDownModule():
    for p in PROCS:
        p.kill()


def call(port, method, path, body=None, content_type=None, cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if cookie is not None:
        headers["Cookie"] = cookie
    c.request(method, path, body=body, headers=headers)
    r = c.getresponse()
    got = r.read()
    c.close()
    return r.status, r, got


def conforms(port, method, path, status, r, body):
    """An answer is one the served document declares for that operation and status, with a body its schema accepts."""
    doc = DOCS[port]
    template = "/notes/{id}" if path.startswith("/notes/") else path
    responses = doc["paths"][template][method.lower()]["responses"]
    assert str(status) in responses, (method, path, status, "is not a status the document declares")
    declared = responses[str(status)]
    if "$ref" in declared:
        declared = doc["components"]["responses"][declared["$ref"].split("/")[-1]]
    (media, content), = declared["content"].items()
    assert r.getheader("Content-Type") == media, (path, r.getheader("Content-Type"), media)
    schema = dict(content["schema"], components=doc["components"])
    jsonschema.validate(json.loads(body), schema)


def asked(port, method, path, body=None, content_type=None, cookie=None):
    status, r, got = call(port, method, path, body, content_type, cookie)
    conforms(port, method, path, status, r, got)
    return status, r, got


class InTheDeclaredShape(unittest.TestCase):
    def test_a_body_that_is_not_json_is_a_400_in_the_form(self):
        status, r, body = asked(FORMED, "POST", "/notes", BAD_JSON, JSON)
        self.assertEqual((status, r.getheader("Content-Type")), (400, JSON))
        self.assertEqual(json.loads(body), {"error": {"status": 400, "message": "unexpected end of input at byte 8", "details": []}})

    def test_a_body_with_several_errors_lists_each_in_the_form(self):
        for method, path in [("POST", "/notes"), ("PUT", "/notes/5")]:
            status, r, body = asked(FORMED, method, path, SEVERAL, JSON)
            self.assertEqual(status, 422)
            error = json.loads(body)["error"]
            self.assertEqual(error["status"], 422)
            self.assertEqual(error["details"], [{"field": p, "issue": i} for p, i in zip(SEVERAL_POINTERS, SEVERAL_ISSUES)])
            self.assertEqual(error["message"], "; ".join("%s: %s" % pi for pi in zip(SEVERAL_POINTERS, SEVERAL_ISSUES)))

    def test_an_error_at_the_root_of_a_body_is_named_body_in_the_message(self):
        # Its pointer is RFC 6901's root, "", in the form's list and in problem+json; the sentence names it `body`.
        status, r, body = asked(FORMED, "POST", "/notes", b'[]', JSON)
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(body), {"error": {"status": 422, "message": "body: has the wrong type",
                                                      "details": [{"field": "", "issue": "has the wrong type"}]}})
        status, r, body = asked(PLAIN, "POST", "/notes", b'[]', JSON)
        self.assertEqual((status, r.getheader("Content-Type")), (422, PROBLEM))
        self.assertEqual(json.loads(body)["errors"], [{"pointer": "", "code": "type", "detail": "has the wrong type"}])

    def test_a_wrong_content_type_is_a_415_in_the_form(self):
        for content_type in [None, "text/plain", "application/jsonx"]:
            status, r, body = asked(FORMED, "POST", "/notes", b'{"text":"hi"}', content_type)
            self.assertEqual(status, 415, content_type)
            self.assertEqual(json.loads(body), {"error": {"status": 415, "message": "send Content-Type: application/json", "details": []}})

    def test_a_parameter_and_a_body_refusal_of_one_operation_have_one_shape(self):
        status, r, by_param = asked(FORMED, "PUT", "/notes/0", b'{"text":"hi"}', JSON)
        self.assertEqual(status, 422)
        status, r, by_body = asked(FORMED, "PUT", "/notes/5", b'{"text":""}', JSON)
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(by_param), {"error": {"status": 422, "message": "/path/id: is below the minimum",
                                                          "details": [{"field": "/path/id", "issue": "is below the minimum"}]}})
        self.assertEqual(json.loads(by_body), {"error": {"status": 422, "message": "/text: is too short",
                                                         "details": [{"field": "/text", "issue": "is too short"}]}})

    def test_the_layers_404_and_405_are_in_the_form(self):
        status, r, body = call(FORMED, "GET", "/nope")
        self.assertEqual((status, r.getheader("Content-Type")), (404, JSON))
        self.assertEqual(json.loads(body), {"error": {"status": 404, "message": "no such route", "details": []}})
        status, r, body = call(FORMED, "DELETE", "/notes/5")
        self.assertEqual((status, r.getheader("Allow")), (405, "PUT, GET, OPTIONS"))
        self.assertEqual(json.loads(body), {"error": {"status": 405, "message": "method not allowed", "details": []}})

    def test_a_good_body_reaches_the_handler(self):
        status, r, body = asked(FORMED, "POST", "/notes", '{"text":"h\\u00e9","tags":["a"]}'.encode(), "application/json; charset=utf-8")
        self.assertEqual(status, 201)
        note = json.loads(body)
        self.assertEqual((note["text"], note["tags"]), ("hé", ["a"]))
        status, r, body = asked(FORMED, "PUT", "/notes/7", b'{"text":"x"}', JSON)
        self.assertEqual((status, json.loads(body)), (200, {"id": 7, "text": "x"}))


class Cookies(unittest.TestCase):
    def test_a_cookie_reaches_the_handler_judged(self):
        for port in (FORMED, PLAIN):
            for cookie, theme in [("session=abc", "light"), ("theme=dark; session=abc; other=1; other=2", "dark"),
                                  (";; junk; =x; session=\"abc\"; theme=light", "light")]:
                status, r, body = asked(port, "GET", "/notes/5", cookie=cookie)
                self.assertEqual((status, json.loads(body)), (200, {"id": 5, "theme": theme}), cookie)

    def test_a_missing_repeated_or_bad_cookie_is_the_operations_422(self):
        for cookie, pointer, issue, code in [(None, "/cookie/session", "is required", "required"),
                                             ("session=a; session=b", "/cookie/session", "is given more than once", "duplicate"),
                                             ("Session=a", "/cookie/session", "is required", "required"),
                                             ("session=a; theme=blue", "/cookie/theme", "is not one of the allowed values", "choice"),
                                             ('session=""', "/cookie/session", "is too short", "min_length")]:
            status, r, body = asked(FORMED, "GET", "/notes/5", cookie=cookie)
            self.assertEqual((status, json.loads(body)), (422, {"error": {"status": 422, "message": "%s: %s" % (pointer, issue),
                                                                          "details": [{"field": pointer, "issue": issue}]}}), cookie)
            status, r, body = asked(PLAIN, "GET", "/notes/5", cookie=cookie)
            self.assertEqual((status, r.getheader("Content-Type")), (422, "application/problem+json"), cookie)
            self.assertEqual(json.loads(body)["errors"], [{"pointer": pointer, "code": code, "detail": issue}], cookie)

    def test_the_cookies_are_documented_in_cookie(self):
        for port in (FORMED, PLAIN):
            parameters = DOCS[port]["paths"]["/notes/{id}"]["get"]["parameters"]
            self.assertEqual([(p["name"], p["in"], p["required"]) for p in parameters], [("session", "cookie", True), ("theme", "cookie", False)])
            self.assertEqual(parameters[1]["schema"], {"type": "string", "enum": ["light", "dark"], "default": "light"})


PROBLEM = "application/problem+json"


class WithoutAForm(unittest.TestCase):
    def test_the_same_requests_are_problem_json_byte_for_byte(self):
        self.assertEqual(asked(PLAIN, "POST", "/notes", BAD_JSON, JSON)[2],
                         b'{"type":"about:blank","title":"Bad Request","status":400,"detail":"unexpected end of input at byte 8"}')
        self.assertEqual(asked(PLAIN, "POST", "/notes", b'{"text":"hi"}', "text/plain")[2],
                         b'{"type":"about:blank","title":"Unsupported Media Type","status":415,"detail":"send Content-Type: application/json"}')
        entries = [{"pointer": "/text", "code": "min_length", "detail": "is too short"},
                   {"pointer": "/tags", "code": "max_items", "detail": "has too many items"},
                   {"pointer": "/tags/0", "code": "min_length", "detail": "is too short"},
                   {"pointer": "/x", "code": "unknown", "detail": "is not a known field"}]
        want = {"type": "about:blank", "title": "Unprocessable Content", "status": 422, "count": 4, "errors": entries}
        status, r, body = asked(PLAIN, "PUT", "/notes/5", SEVERAL, JSON)
        self.assertEqual((status, r.getheader("Content-Type")), (422, PROBLEM))
        self.assertEqual(body, json.dumps(want, separators=(",", ":")).encode())
        status, r, body = asked(PLAIN, "PUT", "/notes/0", b'{"text":"hi"}', JSON)
        self.assertEqual((status, r.getheader("Content-Type")), (422, PROBLEM))
        self.assertEqual(json.loads(body)["errors"], [{"pointer": "/path/id", "code": "minimum", "detail": "is below the minimum"}])
        status, r, body = call(PLAIN, "GET", "/nope")
        self.assertEqual((status, r.getheader("Content-Type")), (404, PROBLEM))


class TheDocument(unittest.TestCase):
    def test_each_refusal_is_described_in_the_form_or_as_the_problem_response(self):
        formed, plain = copy.deepcopy(DOCS[FORMED]), DOCS[PLAIN]
        for path, method, statuses in [("/notes", "post", ["400", "415", "422"]), ("/notes/{id}", "put", ["400", "415", "422"]),
                                       ("/notes/{id}", "get", ["422"])]:
            for status in statuses:
                self.assertEqual(plain["paths"][path][method]["responses"][status], {"$ref": "#/components/responses/Problem"})
                declared = formed["paths"][path][method]["responses"][status]
                (media, content), = declared["content"].items()
                self.assertEqual(media, JSON)
                error = content["schema"]["properties"]["error"]
                self.assertEqual(error["properties"]["status"], {"const": int(status)})
                self.assertEqual(error["properties"]["details"]["items"]["required"], ["field", "issue"])
                self.assertEqual(error["additionalProperties"], False)
                # Apart from the refusals, the two documents are one.
                formed["paths"][path][method]["responses"][status] = plain["paths"][path][method]["responses"][status]
        self.assertEqual(formed, plain)

    def test_both_documents_are_valid_openapi_3_1(self):
        validate_openapi(DOCS[FORMED])
        validate_openapi(DOCS[PLAIN])

    def test_generated_requests_from_each_document_get_conforming_answers(self):
        for port in (FORMED, PLAIN):
            run = subprocess.run(
                [sys.executable, "-m", "schemathesis.cli", "run", "http://127.0.0.1:%d/openapi.json" % port,
                 "--checks", "all", "--max-examples", os.environ.get("EXAMPLES", "60"), "--no-color"],
                capture_output=True, text=True, env=dict(os.environ, SCHEMATHESIS_HOOKS=""), timeout=600)
            sys.stdout.write(run.stdout[-2000:])
            self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-1500:])


class Refused(unittest.TestCase):
    def test_a_mode_that_is_not_plain_stops_the_start(self):
        for extra in [["formed"], ["plain", "x"]]:
            run = subprocess.run([BIN, str(free_port()), *extra], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 2, extra)


if __name__ == "__main__":
    unittest.main(verbosity=2)
