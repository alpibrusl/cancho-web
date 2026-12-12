# cancho-web: a FastAPI-shaped layer for cancho

> **Status: design, one real example built (§7), its declaration half extracted (§8), and parameters validated by
> construction built (§9, 2026-10-08)**: the module `web` (`src/web.cho`, `src/openapi.cho` for the document, `src/refusals.cho` for error forms and bodies and `src/templates.cho` for path templates, §19) writes the router and the OpenAPI document from one declaration, and
> `web.dispatch` judges a request's declared parameters before the handler runs. Middleware is not built; the first section
> says what this does *not* try to be.

## 1. What it is, and is not

FastAPI is routes + validated bodies + dependency injection + generated docs +
`async`. This takes the first, second and fourth, restates the third, and does
not do the fifth.

| FastAPI | Here |
|---|---|
| path operations (decorators) | a route table built at start-up (`std.route`), dispatched on the route id the router returns |
| typed path/query parameters | `route.param_nat`, `http.query_value`, declared with the route so the OpenAPI document knows them |
| request body validation (pydantic) | [`cancho-schema`](https://github.com/alpibrusl/cancho-schema): the same declaration validates and documents |
| error responses | `application/problem+json`, produced by the layer, never by hand |
| OpenAPI + `/docs` | `GET /openapi.json` generated from the route table at start-up; a docs UI later, as static content |
| dependency injection | **not done.** Lex has no closures and no reflection; "dependencies" are the arguments a handler is given, explicit and visible in its signature (and so in its authority) |
| `async`/`await` | **not done.** One thread, a `Poller`, no blocking call; more cores by `reuseport` and more processes, or threads (`examples/users_threads`, §10) |

It sits on `http.server`, the package `cancho` ships in `packages/http-server/`
(`docs/http-server.md` there): sockets, framing, pipelining, back-pressure,
timeouts. That layer returns one whole request at a time and takes an answer.

## 2. The constraint that shapes it

The obvious API is `web.serve(app, handler)`: the framework owns the loop and
calls a handler. **It does not type-check** in cancho today, and the reason was
reproduced rather than assumed (`cancho` `docs/http-server.md` §2): a function
value's type may mention only regions already in scope, and a request is a view
of a buffer the loop borrowed itself. A handler cannot be handed a view of
buffers it cannot name a region for.

So the application keeps its loop, and this layer is **the middle of it**:

```
loop {
    srv = server.wait(heap, srv, clock, listener, 1000);
    while ((slot = server.next(heap, srv)) >= 0) {
        // web: match the route, read the typed params, validate the body,
        //      run the middleware that is registered, build the answer
        // app: the handler, an ordinary function the app writes
        server.respond(srv, answer);
    }
}
```

`web` provides `dispatch`: given the request views it answers *which route, its
parameters in a slot table, and whether the body validated against the route's
schema* -- or the problem+json answer itself when something is wrong with the
request. The application's handler runs only for requests that survived. The
handler is a `match` on the route id, as `examples/api`'s `handle` is: a
decorator is a name beside a function, and a `match` is the same thing in a form
the checker can read.

A framework that owns the loop would need higher-rank function types in the
compiler. That is recorded as the thing to ask for **if** hand-written dispatch
turns out to be the cost people actually mind; it is not proposed here.

## 3. Middleware

A middleware is a function the application calls in an order it can see, around
the handler: request id, access log, timing (the `Clock` capability), a body
size limit. There is no chain object because a chain of function values hits the
same wall as §2, and an explicit sequence of calls is more legible than a
registered list. The layer supplies the standard ones as plain functions.

## 4. Authority is the feature

Every handler's signature lists what it can touch (`heap`, `conn_write`, a
filesystem path...) and `cancho authority` reports it for the whole program.
A web layer that hid capabilities behind injection would throw that away. The
test of the layer is that a compiled service reports `net_in`, `conn_*`,
`poll`, `clock`, `heap` -- and no `ffi`.

## 5. Milestones

Each is a thing that runs and is tested before the next starts.

1. **Hello.** A service that fetches `http.server` from the `cancho` store and
   answers `/health`. Establishes the build: `vcs fetch` + `build --std`, and CI
   pinned to a `cancho` release.
2. **Routes and parameters.** Declared once, with parameter types; a bad
   parameter is a 422 problem+json by construction.
3. **Bodies.** Validation through `cancho-schema`; the handler reads through the
   slot table.
4. **OpenAPI.** The document generated at start-up, checked against a stock
   OpenAPI validator, and diffed in CI so a change to the API is a visible
   change to a file.
5. **Middleware.** Request id, access log, timing.
6. **Measured.** The same app as a FastAPI service, on the benchmark `cancho`
   already carries (`benches/server/`): requests a second and the tail. The
   `cancho` figure for the bare loop is the ceiling this layer is accountable
   to; what it costs is measured, not promised.

## 6. Open questions

1. **Where `http.server` lives.** In `cancho/packages/` today, where the
   compiler's conformance tests use it. When this repository has code that
   depends on it, it should probably move here and `cancho` keep a copy of the
   example as its regression test; that is a decision for then.
2. **Versioning against the compiler.** A `cancho` store records no hash of
   the `std` it was published against, so this repository's CI pins a `cancho`
   release explicitly.
3. **Streaming and TLS.** `http.server` hands over whole requests: bodies larger than its buffer are a 413 today, and `Expect: 100-continue`
   is open. *Corrected 2026-10-08: this item used to list TLS as open too. `cancho` now has a TLS 1.3 server and `http.server` a byte-fed
   mode that a terminator drives (`docs/http-server.md` section 11, `examples/https_hello`), and a response can be streamed. This layer
   uses neither: see §10.*

## 7. What building a real service found

`examples/users` is milestones 1-3 and 4 (by hand) built as a service rather than
a framework: routes with typed parameters, a body validated by `cancho-schema`,
`problem+json` errors, and an OpenAPI document that embeds the generated schemas.
`tests/e2e.py` runs it on a real socket and holds it to that document, and
Schemathesis generates requests from the document. It is the reason to write
examples before the layer: a framework extracted from nothing would have encoded
the wrong decisions.

**Defects it found in `cancho-schema`** (fixed there, recorded in that repo's
design §11-§12): `150.0` is an integer, and string length counts code points. Both
were decisions the schema repository's own tests agreed with, because the tests
had been shaped to the decisions. Schemathesis, which reads the generated document
the way the standard does, disagreed on the first run.

**Defects it found in this repository's own example**, fixed here: an unknown query
parameter has to be refused for the reason an unknown body field is; the document
must state the integer maximum the server enforces (a 17-digit limit that is true
of the server and false of the contract is a defect in the contract); and
`json.to_int` on a float-spelled integer answered 0, which would have stored
`"age": 0` silently (hence `schema.to_int`).

**Gaps in the packages underneath -- found by this example, since fixed** (`cancho`,
`http-server.md` §8, `http.md`, `json.md` §6.1; each with a test that fails without it):

* `server.reply` hard-coded `Content-Type: application/json`, so `problem+json` needed
  the example's own `reply_as`. **Fixed:** `server.reply_as` takes the content type.
* `http.respond_head` always wrote `Content-Length`, so a correct `204 No Content`
  was impossible and `DELETE` answered 200 with the deleted record. **Fixed:**
  `http.respond_no_content` / `server.reply_empty` write a `204`/`304` head with
  neither header; `DELETE` is a `204`, the document declares it with no `content`, and
  `tests/e2e.py` checks that the answer has no body and neither header and that two
  pipelined `204`s and a `200` stay framed.
* `json.Writer` could not splice a fragment, so the OpenAPI document and the list were
  assembled with `Buffer`s, correct only by construction. **Fixed:**
  `json.put_fragment` takes any complete JSON value and *checks* it (a fragment that is
  not exactly one value traps). The document's static `paths` is now a fragment, so a
  typo stops the service at start-up instead of serving an invalid document.
* The store was fixed-capacity (10,000 users, 4 MiB) because a `res` field cannot be
  replaced through a `&!` reference. **Fixed in the example, not in `cancho`:** growing
  takes and returns the `Store` by value, as `std.buffer` and `std.vec` do (reading and
  deleting still go by reference). It now grows to 100,000 users or 64 MiB;
  `Growth.test_the_store_grows_past_what_the_old_fixed_arena_held` creates 12,000
  ~400-byte users (4.8 MB, past the old arena) and fails with a `503` when the arena
  is capped at the old size.

**What the benchmark found** (`docs/benchmarks.md`): the comparison with Go and C
showed the page endpoint at 0.62x of Go, for two reasons, both fixed. The example
re-validated stored users with `json.put_fragment` although the store only ever holds
what `render_user` wrote from a body that had just validated, so the page now splices
them as bytes (40,000 -> 62,000 requests a second); and `std.buffer.append` in `cancho`
copied one byte at a time through `push` (62,000 -> 71,000, cancho PR #181). The first is
a design point for the framework layer: a value validated on the way in and rendered by
the program itself should not be validated again on the way out. `put_fragment` stays
for what the program did *not* render.

**What the example does not test yet:** TLS, streaming bodies, shared state between threads (§10 says what exists in `cancho` for each).

## 8. The declaration half, built

**What was wrong.** `examples/users` said what its routes were three times: in the `std.route`
table, in the `if` chain that tests the id the router returns, and in a hand-written JSON string
of OpenAPI `paths`. Nothing made them agree. A route could be served and undocumented, or
documented with a parameter the handler never read; the end-to-end contract tests and Schemathesis
catch the second kind only for operations that are documented.

**What `src/web.cho` is.** An operation is declared once:

```
let (api, op) = web.operation(heap, api, "GET", "/users/:id", "getUser");
api = web.path_param(heap, api, op, "id", path_id);        // a cancho-schema node
api = web.respond(heap, api, op, 200, "the user", user);
api = web.respond_problem(heap, api, op, 404);
```

`operation` registers the route and answers its id -- the number the handler tests -- and everything
declared after it about that id is what `web.openapi` writes: path and query parameters, the body,
the responses (with a header, a `$ref` to a named component, or the shared problem response), and
`components.schemas` generated by `cancho-schema` from the nodes the application validates with.
`internal` registers a route that is served and not documented (the document itself). `web.find`
is `route.find` over the declared router. The representation is a router, a text pool and one
`Vec[int]` of 8-int records: declaring is `O(1)`, `openapi` scans them once at start-up. *(Corrected 2026-10-08: `openapi` did not scan them once. It rescanned the records inside loops that already did, and called `op_at`, a scan, so generating the document for 4,000 operations took 103 s. `op_at` is an index lookup now and it takes 1.1 s; it is still quadratic, 8 s at 10,000. `docs/benchmarks.md`, "Does the size of the API matter?".)* *(Corrected again 2026-12-11: it is linear now (§21): one pass builds an index of the records, and a document of 2,000 operations takes 2 ms. Declaring is not `O(1)` either: `template_takes` compares each new template with every earlier operation's, so declaring 4,000 operations takes about 0.2 s (§21.5).)*

**How it was checked.** The refactor had a fixed point: the hand-written document the service
already served. The generated document is **byte-for-byte identical** to it (`cmp`), and is now
checked in as `examples/users/openapi.json` and compared with what the service serves by an
end-to-end test, which fails when a declaration changes (checked by changing one description).
`tests/web_test.cho` compares documents derived by hand with the output for a minimal API, shared
path parameters with `$ref`s and the problem response, and query/body/header/hidden routes with
the routing the declaration also made. Throughput is unchanged: GET one 123,200-124,500 against
113,900-123,600 for the hand-written routes and a page 70,800-75,700 against 70,400-72,500
(alternated, three rounds each; the spread is run-to-run noise).

**Who may call, and a declared error shape.** An operation can say which credentials it takes: `bearer_scheme` lists an HTTP bearer scheme under `components.securitySchemes`; `require` adds one alternative to an operation's `security` (the caller needs one of them); `no_auth` writes `security: []` for an open operation; `default_require` writes the document's own default, which an operation without a `require` inherits. An API whose errors are not `application/problem+json` names a component `Error` and answers with `respond_error`, which is a `$ref` to `components.responses.Error` that carries the status's own description (OpenAPI 3.1 allows that on a reference). It is the description only: nothing here checks a token, and a service keeps its own gate. Nothing is written for any of it unless it was declared: the users document is unchanged byte for byte. `tests/web_test.cho` compares a document with two alternatives, an open operation under a default and the error response with one derived by hand, and the same document is a valid OpenAPI 3.1 file for `openapi-spec-validator`. It came from `cancho-hooks`, whose 26 routes in three token scopes were described by hand (cancho-web#14).

**What `cancho-hooks` needed that this did not have.** Moving that service's 26 routes onto `web` (its `docs/openapi.json` is now generated from them) found six things the layer could not say, each now a call: `header_param` (a request header such as `Idempotency-Key`, written as a header parameter and not routed), `optional_body` (`required: false`), `respond_text` (a `text/plain` answer: its Prometheus exposition), `summary` and `describe` (an operation's own words), `describe_param` (a parameter's description, written once for a path parameter) and `about` (the document's `info.summary` and `info.description`). Nothing is written for any of them unless it was declared. And it needed `web` to be a **package**: `scripts/publish.sh` writes `.cancho-vcs` from `src/web.cho` (with `cancho-schema` as its requirement, at the commit `ci.yml` builds with) so that a project names `web` in its `cancho.toml` instead of copying the file; `scripts/publish.sh --check` fails when the committed store is not what the source publishes.

**Asking who may call.** The same declaration can be read back: `requirements`, `requirement` and `is_open` answer, for an operation id, the alternatives the document writes for it (its own, else the default; open; nothing declared). It is the accessor a service needs to derive its gate from the declaration instead of keeping a table beside it (`cancho-hooks` keeps one and tests that the two agree). It has no more authority than `web.openapi`: it reads records, and a service that makes its gate depend on it has made `declare` order and `require` calls part of its security, which is a decision for that service. Not built: a caller that matches the alternatives against a request's credentials; nothing in `web` knows what a token is.

**What it does not do, and why.**

* **It does not own the loop.** (*Corrected 2026-10-08: §9 built `web.dispatch`, which the application calls in its loop; it routes and judges parameters, and the handler is still an `if` on the id.*) The application keeps its loop and its `if` on the id, for the reason
  in §2: a callback cannot be handed a view of the loop's buffers. A named constant per id, checked
  against what `operation` returned at start-up, would remove the one remaining way for the `if`
  and the declaration to disagree; it is not built.
* **It does not validate parameters for the handler.** `route.param_nat` and `http.query_value` are
  still the handler's, and a path or query parameter that fails its declared schema is still a check
  the handler makes -- although the declaration now says what that schema is. Making a bad
  parameter a `422` by construction was the next slice and is built (§9): `web.dispatch` writes the answer.
* **Responses are documented, not enforced.** `respond` says what a handler may answer; nothing
  checks that it did. The contract test does, per request, from outside.

## 9. Parameters by construction

> **Status: built (2026-10-08), with the corrections of §9.10.** `web.dispatch`, `web.slot`, `web.most_args` and the
> accessors are in `src/web.cho`, `examples/users` uses them, and §9.7 says what was shown. This section was written as a
> design first and is kept as it was written except where a sentence turned out false: those are corrected in place and
> listed in §9.10. `examples/users_pg` and `examples/users_threads` were converted afterwards (§9.10).

### 9.1 The problem, in the code as it stands

`examples/users` declares `limit` once, as a schema node with the range 1..100, and then checks
it again by hand: `default_limit()`, `max_limit()`, `query_number`, `query_keys_known`, the
`if limit < 1 || limit > max_limit()` in `list`, and `route.param_nat` plus `id < 1` in `one`.
That is the same fact written twice, in a place where nothing makes the two agree -- the
failure §8 was written to remove for routes and documents. A handler that forgets one of those
checks serves a request the contract says is invalid, and only Schemathesis, from outside, would
notice. FastAPI gets this by reflecting on a function's type hints; cancho has no reflection,
and `docs/design.md` §2 rules out the callback that would make the handler's signature the
declaration. So the declaration stays data (`cancho-schema`, §2 of its design: *why data, not
types*) and the question is only how the *values* reach the handler.

### 9.2 Decision: a slot table, filled by `web.dispatch`

`web.dispatch` is a function the application calls in its own loop, at the place where
`handle` calls `web.find` today. It is not a callback and owns nothing:

```
let (answer, id) = web.dispatch(heap, api, sc, request, table, params, args, scratch, out, keep);
if id != web.answered() {
    // the route matched and every declared parameter is valid; read them from `args`
    let limit  = web.int_arg(args, limit_slot);      // a valid int if it was present: ask `web.present`
    let offset = web.int_arg(args, offset_slot);
} // else: `answer` already holds the 404, 405 or 422; send it
```

* **a route id**: the handler runs. `out` is untouched. For each declared parameter of that
  operation, `args` holds two ints (§9.3), in declaration order.
* **`web.answered()` (-1)**: dispatch has already written the whole answer to `out` -- the 404 for no such
  path, the 405 with `Allow` (the code `handle` has today, moved), or the 422 for a parameter.
  The caller sends it. The handler does not run, so it cannot forget the check.
* **Slots are numbers learned at start-up**, the way operation ids are: `web.query_param`
  and `web.path_param` keep returning `Api` (existing callers do not change), and a new
  `web.slot(api, op, "limit")` answers the index once, which the service keeps in a `let`.
  Asking by name per request is not offered: it would be a string comparison in the hot loop
  for a fact known at start-up.
* **`args` is a caller-owned `[int]`**, sized by `web.most_args(api)` exactly as `params` is
  sized by `web.most_params(api)` today. No allocation per request, no new capability:
  `cancho authority` reports what it reports now.

**Why this and not the alternatives.**

| | Verdict |
|---|---|
| **A generated record per operation** (`pgen`-style: a tool writes `struct ListUsersArgs`) | The shape is right and cancho has the precedent (`cancho-pg`). Rejected *for now*: the declaration is a program that runs at start-up (`setup`), so a generator would have to run the service or re-read `.cho` source; that is a build stage and a second source of truth for a saving of one `let`. Open for later (§9.9). |
| **A guard the handler calls** (`if !web.check_query(...) { return ... }`) | Smaller, and wrong: it moves the forgotten check from three places to one *call*, which can still be forgotten. The point is that the handler is not reached. |
| **A callback with typed arguments** | Does not type-check (§2). |
| **A slot table** | `cancho-schema` already works this way: `validate` fills `slots`, each a tape node or -1, and the handler reads through them; `route.find` already fills `params`. A third table of the same kind is the existing idiom, costs nothing per request, and is read with plain indexing. |

### 9.3 What a slot holds

Two ints per parameter, `(a, b)`, by the kind of its schema node:

| node | `a` | `b` |
|---|---|---|
| integer | the value, or the declared default when absent | `1` present in the request, `0` absent |
| string, choice | start of the value in the request head, or -1 | end, or -1 |
| bool | `0` or `1` (default if absent) | present flag |

Text slots are offsets into **the request head** (`request`), one base for path, query and
header alike, so `request[a..b]` is the value with no copy and the borrow rules already hold
(a handler's request is a borrowed view of the loop's buffers). The offsets are of the value *as sent*; a value is
*judged* decoded (§9.10), and a handler that wants the decoded text decodes it, through `route.param_decoded`.

A parameter that is required and absent never reaches a slot (422). An optional one with no
default has `b = 0`, and the handler asks `web.present`. *Corrected twice. First: a default as a declaration was not built with dispatch (§9.10), and the example kept `default_limit()`, a second copy of a number the document did not state. Then it was built (§12): `web.default_int`, written to the OpenAPI schema as `default` and applied by dispatch, with `present` still false for a request that did not send it.*

### 9.4 What dispatch checks, and what it answers

For the matched operation only, in this order, collecting **every** error as `validate` does for
bodies:

| code | when |
|---|---|
| `required` | a required query or header parameter is absent |
| `unknown` | a query key the operation did not declare (the rule `query_keys_known` encoded), **for an operation that declares at least one query parameter** (§9.10) |
| `duplicate` | a declared query key given twice. `http.query_value` takes the first and ignores the rest; for an API that already refuses unknown keys, silently choosing one is the same defect |
| `type` | an integer parameter is not decimal digits (an optional `-`), or has more than 17 digits |
| `minimum`, `maximum` | outside the node's range |
| `min_length`, `max_length`, `choice` | as `cancho-schema` already names them for bodies |

Text is not coerced: `"5.0"`, `"+5"`, `" 5"`, `"0x5"` and the empty string are `type`. Leading
zeros stay accepted, because `number_of` accepts them now and the point of this slice is not to
change which requests are valid (§9.8 keeps the contract fixed). The 17-digit cap is the one
`route.param_nat` has, and the reason is the same (19 digits would overflow an `int`), so no input
reaches an overflow.

The answer is the `problem+json` the body path already produces, with the same `count` and
`errors` members. `Problem.errors[].pointer` is **kept**, so the generated `Problem` component and
`openapi.json` do not change: a parameter's pointer is its address in the request,
`/query/limit`, `/path/id`, `/header/idempotency-key`. (A pointer that does not point into a JSON
document is a stretch of RFC 6901, and the alternative -- an additive optional `in` and `name` --
is in §9.9. The first costs no change to the contract; the second is more honest.)

An operation with no declared parameters pays one comparison of a count.

### 9.5 What it needs from `cancho-schema`

One entry point, because "the same nodes validate and document" is the property that makes this
framework worth having, and `web` must not grow a second validator for scalars:

```
pub fn check_text(s: &Schema, node: int, text: &[byte]) -> int   // 0, or an error code
pub fn int_of_text(text: &[byte]) -> int                          // after check_text said 0
```

Text is the input, not a JSON tape: the rules are `to_int`'s (no float spelling, no coercion)
applied to a decimal string, and the string rules are `cancho-schema` §12's (code points, not
bytes). This is a change in the other repository, first, with its own tests and design entry;
this repository's CI then bumps `SCHEMA_REV`. It is the one dependency of the slice.

### 9.6 What changes in `examples/users`

`query_number`, `query_keys_known`, `number_of`, `default_limit`, `max_limit`, the two range
checks in `list` and the `id < 1` check in `one` are deleted -- the handler receives `limit`,
`offset` and `id` already valid. That is the measure of the slice: **the example loses code**,
and `web` gains the one place that has it. `cancho-hooks` (26 routes) is the second consumer
and the check that the slot API is not shaped to one example.

### 9.7 What had to be shown before this was called done, and what was

1. **The contract does not move.** `examples/users/openapi.json` byte-identical (`cmp`), the same fixed point §8 used.
   *Shown:* the end-to-end test that compares the served document with the file passes, unchanged.
2. **The answers do not move, except one.** The existing 27 end-to-end tests, Schemathesis included, pass; the single change
   is the 422 for a bad parameter, which becomes the `errors` list above. *Shown, with two more changes the design did not
   foresee* (§9.10: a value is judged decoded, so `limit=%35` is now 5 and was a 422; and the default `detail` sentences are now the codes'). The one test that
   needed a change was not changed: it asserts a status, not a sentence.
3. **A rule tag per refusal.** *Shown:* `tests/web_test.cho` has seven dispatch tests (14 in the file) with a case for every code in
   §9.4, for each place (path, query, header), for several errors at once, for two path parameters, and for the cases that
   must *not* refuse (a declared key, an optional absent, a value at the end of its range, a header that contains `%zz`).
4. **No input reaches a panic.** *Shown for what dispatch can be handed:* 2,000 unknown keys (counted to 64, 16 listed), 2,000
   copies of a known key (one `duplicate`), one 20,000-byte key, a header that is not text, `%zz`, `%ff`, an integer of 20 digits,
   a `%00` (refused as `nul` by a string that forbids it, and as a `choice` by one that does not allow it), and a scratch buffer too small.
   **Not shown as written:** the design named 10,000 repeated keys and an embedded raw NUL. A head is limited to 65,536 bytes
   (`http.max_head`), so 2,000 is what fits in a useful query, and `http.parse` refuses a raw 0xFF in the request target (tested), so a
   byte that is not text arrives in a header or percent-encoded. Linear in the query: two passes over it per declared parameter,
   and the unknown-key pass stops at 64 errors.
5. **The cost, measured, not argued.** `benches/ab.sh` alternates the old build (`main`) and the new one, on the workloads of
   `benches/run.sh` plus `GET /users?limit=0`, six rounds, server on core 0 and `kload` on cores 2 and 3. **This VM is slower than the one
   `docs/benchmarks.md` was measured on** (a read here is about 86,000, not 129,000), so only the ratios are comparable.

   | requests a second, median of 6 | before | after | after / before |
   |---|---:|---:|---:|
   | GET one user | 86,140 | 84,816 | 0.985 |
   | GET a page of 20 | 76,294 | 74,451 | 0.976 |
   | POST, invalid body (422) | 63,011 | 62,739 | 0.996 |
   | POST, create | 55,507 | 54,559 | 0.983 |
   | GET `/users?limit=0` (a parameter refused) | 81,516 | 73,011 | **0.896** |

   Within the 5% the figures of this VM move by, **except the refusal of a parameter, which is 10% slower**: it judges the request
   twice (a pass that answers 0 or not, then a pass that writes the entries) and builds a JSON document per error where the
   hand-written code wrote one fixed sentence. A rejected *body*, the case this section promised would not move, did not.
   **The first implementation was slower** (0.93-0.94 on a read, repeated in two runs, outside the noise): it scanned every
   record of the declaration for each request, so its cost grew with the size of the API and not with the operation. §9.10.

### 9.8 What this deliberately is not

* **Not bodies.** A body gives the handler a tape and its slots, an allocation per request and a
  different shape; parameters are a few ints. Bodies are the next slice, and they reuse the idiom
  (`web.dispatch` would also fill the body's `slots`), but they are not designed here.
* **Not dependency injection**, and not middleware: nothing runs but the checks the declaration
  already states. A handler's authority is still its signature.
* **Not a new way to say a route.** `web.operation`, `web.find`, `web.openapi` and every
  existing `*_param` call are unchanged; a service that keeps calling `web.find` keeps working.
  Dispatch is additive, and `web.find` remains the thing it calls.

### 9.9 Open questions, as they stand

1. **Offsets or decoded text.** *Answered:* the slot keeps offsets of the raw value, a value is judged decoded into a `scratch`
   the caller owns (§9.10), and a handler that wants the decoded text decodes it.
2. **`pointer` for a parameter.** *Answered as proposed:* `/query/limit`, `/path/id`, `/header/Idempotency-Key`; `Problem`
   is unchanged. To be revisited if a client is found that dislikes it.
3. **Leading zeros and `-0`.** Accepted, as before (`cancho-schema` §14 says so); a stricter rule is a contract change and belongs in a slice of its own.
4. **Generated constants for ids and slots** (§9.2, first row). Still open: `examples/users` keeps three `web.slot` lookups at start-up, which is not a burden at this size.
5. **Defaults as a declaration.** Still open, and now the next step for parameters: the document needs `"default"` inside the parameter's
   schema, which means splicing into the fragment `cancho-schema` writes.
6. **Headers.** *Answered:* looked up by a lowercase copy of the declared name kept in the text pool, so the document keeps the
   declared spelling and the lookup ignores case. `cancho-hooks`'s `Idempotency-Key` is the case to design against, and is not yet a consumer of `dispatch`.

### 9.10 What building it found, and what it changed in the design above

* **`cancho-schema` needed more than one function.** `check_text`, `int_of_text` and `bool_of_text` (its design §14), and then
  `is_int`, `is_bool` and `is_string`, because a slot keeps the value in the shape its node says and `web` had no way to ask. And the
  first merge forgot to republish the store consumers build from, so nothing could use them: it now has a CI step that fails when
  the committed store is not what the source publishes.
* **One error per parameter, the first, and `range` instead of a 17-digit cap** (decided in `cancho-schema` §14). The cap came
  from the hand-written `number_of`; a cap the node does not state is the defect §7 describes.
* **A value is judged decoded.** Percent-decoding needs a destination, so `dispatch` takes a `scratch` the caller allocates once
  (the example gives it 256 bytes); a path or query value that is longer is `max_length`, whatever its kind, and a bad escape is
  `type`. In a query `+` is a space; in a path it is not; a header is judged as sent (`%zz` is three characters of one). The change
  that follows is visible: `/users?limit=%35` was a 422 and is a 200, and `/users/%35` is user 5.
* **An operation that declares no query parameter ignores its query string, as before.** The design said "a query key the operation
  did not declare" for every operation. `GET /health?x=1` would then be a 422 the document does not declare for `/health`, and the
  contract test (every response must be declared) would be right to fail it. An operation that declares any query parameter is closed.
  An empty pair (`a=1&&b=2`, or `&`) is a key with no name and is unknown, as `query_keys_known` had it; a trailing `&` is not.
* **No defaults** (§9.3, §9.9).
* **404 and 405 moved into `dispatch`**, byte for byte as `handle` wrote them: the 404 as `problem+json`, the 405 as `{"error":"method not
  allowed"}` with `Allow`, which is not `problem+json` and is not in the document; it was that before and was not changed here.
* **Two passes, not one.** `judge` answers whether anything is wrong and allocates nothing; only a request that fails runs
  `explain`, which writes the entries. The first version ran one function with a buffer in both cases and allocated an empty buffer per
  request; that was part of the first measurement's 6%.
* **Generating the document was the slow part of a large API, and was found only because the benchmark declared one.** `op_at` scanned every record; it is an index lookup now (see §8's correction). A request, by contrast, costs the same in an API of 6, 206 and 2,006 operations, within the noise (`docs/benchmarks.md`).
* **The declaration has an index now.** Each operation's parameters are a chain through their records and `Api` keeps, for each operation, where its
  record and its first parameter are. Before it, `dispatch` scanned the whole declaration per request. This is the claim of §8 ("declaring is
  `O(1)`") made true for reading as well: dispatch costs the parameters of one operation.
* **The unit tests were first written in HTTP/1.1 and trapped:** `http.parse` requires a `Host` header there. They are HTTP/1.0.
* **Mutations.** Twenty changes to `dispatch` and the code under it (the unknown-key pass off, the duplicate check off, a required
  parameter ignored, both bounds off, the header looked up by its declared case, the path offset without its start, `+` not a space,
  the two codes of the scratch room swapped, the second capture read as the first, the pointer not escaped, the first error not
  listed, the `Allow` header lost, a bool read inverted, a header decoded, the empty pair skipped, the chain cut after one
  parameter, a parameter not linked to its operation, an unknown key given the wrong place) each fail at least one test. The
  first round missed one: no test said a header is not decoded; it has one now.
* **Converted later:** `examples/users_pg` and `examples/users_threads` first kept `web.find` and their own checks, so their answer to
  a bad parameter was the old sentence and `users_pg` had not been run (no PostgreSQL server in that session). Both now call `web.dispatch`
  and the hand-written parameter code is deleted. `users_pg` was run against a local PostgreSQL 16: the whole suite (35 tests,
  Schemathesis included) passes blocking and with a pool of 4, as it did before the change; `users_threads`, which has no suite, was
  smoke-tested by hand (health, a refused `limit`, an unknown query key, a bad `id`, a 405, a 404, a create, and its served document equal
  to `users`'s). The suites assert a status and the contract, not a sentence; the sentences now agree by construction. The one
  difference left in `users_pg`: it learns a parameter's slot with `web.slot` on each request, not once at start-up as `users` does.

## 10. What `cancho` has now that this layer has not been tried with

(Written 2026-10-08. §2, §6 and the table of §1 pointed here before this section existed; the claims were taken from the README, which
had been corrected first.)

* **TLS.** `cancho` has a TLS 1.3 server (`packages/tls`; its own notes say it has not been independently reviewed) and `http.server`
  can be driven by bytes instead of sockets, which is how its `examples/https_hello` serves HTTPS. The loop here is the application's
  own, so nothing in `web` stands in the way, but no service in this repository has been put behind it: no example, no test, no
  measurement. Terminate TLS in front.
* **More than one core.** `spawn` and `join`. `examples/users_threads` runs the unchanged loop in two threads (one heap and one clock
  each, one `SO_REUSEPORT` listener). Each thread keeps its own store, so it is not a deployable service: a store the threads share
  is not built.
* **Streaming.** `http.server` can stream a response; `web` cannot declare one. A request body is read whole (a 413 past its buffer).
  *Corrected 2026-11-28: a streamed response can be declared now, and its chunks framed (§13); a request body is still read whole.*

## 11. Middleware and who may call

Status: **built** (`web.guard`, `web.bearer`, `web.unauthorized`, `web.forbidden`, `web.Tokens`, `web.log_line`; `examples/guarded`). §11.9 says what was shown and what building it changed. As in §9, a sentence that turned out false is corrected where it was written.

### 11.1 What is asked for, and what is already there

`web` can *say* who may call an operation (§8: `bearer_scheme`, `require`, `no_auth`, `default_require`, read back with `requirements`,
`requirement`, `is_open`). The document says it; nothing enforces it, and a service keeps its own gate. That is the gap. It is the
same gap §9 closed for parameters: a thing declared once and checked by hand elsewhere, with nothing to stop the two disagreeing.

"Middleware" is the second ask. §3 already decided what it is here: a function the application calls, in an order it can read, around
the handler. There is no registry and no chain, because a chain of function values hits §2's wall (no closures: a handler cannot be
handed to a layer that calls it later). This section decides what the layer *supplies* in that shape.

### 11.2 Decision: the document is the policy, and `web.guard` enforces exactly it

A caller of `GET /admin/x` needs one of the alternatives the document lists for it. `web.guard` is the check of that sentence and no
other:

    let (routed, id) = web.dispatch(heap, api, sc, request, table, params, args, scratch, out, keep);
    if id == web.answered() { return routed; }
    let (gated, allowed) = web.guard(heap, api, tokens, request, table, id, routed, keep);
    if !allowed { return gated; }
    ...handler...

* What is enforced is what `/openapi.json` says. An operation the document lists no security for is open, as it is to a client
  reading the document; `no_auth` is how to say so on purpose when a default exists. (The older comment on `requirements` said a gate
  "should not read" an undeclared operation as open. That caution is kept as advice: declare `default_require`, and an operation
  that forgets to say anything is protected by it, and `web.next_undecided` (§11.11) lists the ones that were not decided so a service can refuse to start. The alternative, a gate that disagrees with the document it publishes, is the
  failure this layer exists to prevent.)
* **Credentials are data, not code.** A verifier cannot be a callback (§2). The application gives `guard` a `Tokens` table: pairs of
  (scheme name, secret). A request's bearer secret is compared with every entry; the scheme(s) it belongs to are the answer. The
  comparison has no early exit on a mismatching byte and visits every entry, so the time does not say which entry came closest. That is
  *not* a claim of constant time: lengths differ and the language does not promise it.
* **Anything richer is the application's.** A signed token (JWT), a database lookup, an expiry: `web.bearer` hands the secret's span to
  the application, and `web.unauthorized` / `web.forbidden` write the two answers, so a service with its own verification still gets the
  wire format right. `guard` is the common case, not the only door.

### 11.3 What it answers

* No `Authorization` header, or one that is not `Bearer <secret>` (the word is case-insensitive, RFC 9110 §11.1): **401**,
  `WWW-Authenticate: Bearer`, `application/problem+json` (title `Unauthorized`).
* A secret in no entry: **401**, `WWW-Authenticate: Bearer error="invalid_token"`.
* A secret that belongs to a scheme the operation does not list: **403**, `WWW-Authenticate: Bearer error="insufficient_scope"`
  (RFC 6750 §3.1), problem+json (title `Forbidden`). "Scope" here is the scheme: the hooks service's three token scopes are three
  schemes.
* A secret that belongs to two schemes passes if either is listed.
* The 401 and 403 are written whether or not the document declares them; the document gains `401`/`403` only if the application
  declares them with `respond_problem` (it should, for an operation that requires credentials).

### 11.4 Order, and what it leaks

`dispatch` runs first, so a request is told its parameters are invalid *before* it is told it is unauthenticated, and a route that does
not exist is a 404 to everybody. Putting `guard` first would need the route, which is `dispatch`'s first step, so the order is not
arbitrary. What the order reveals is the contract, which `/openapi.json` publishes to the same caller; it does not reveal whether a
resource exists (a 404 for a missing user comes from the handler, after `guard`). That is the argument; a service that serves no
public document and wants the other order can call `web.find` first and `guard`, then `dispatch`, at the price of routing twice.

### 11.5 Middleware: what is supplied, what is not

Supplied as plain functions, called in the order the loop reads:

* `web.guard` (above);
* `web.log_line`: one access-log line, `METHOD path status milliseconds`, formatted as bytes. The application writes it
  (`err_write`) and times it (`Clock`, which reads milliseconds), so both capabilities stay in its signature and in `cancho authority`. The **query string is
  not logged**: it is where people put secrets. The path is capped at 200 bytes.

Not supplied, on purpose: a request id (needs entropy: an `Fs("/dev/urandom")` capability the application should choose to hold), CORS
(a policy per deployment), rate limiting (state shared across connections), a body-size limit (`http.server` already refuses past its
buffer with a 413). Each is a few lines in the application, and an application that does not call one cannot be wrapped in it
by accident.

### 11.6 What it costs

`guard` reads the declaration's security records. *Corrected: it first scanned all of them per request (`requirements` scanned; unlike parameters,
security had no index) and this section said that in an API of thousands of operations "it would be the next thing to index". It was: §11.13
measured it, and the security records are now chained per operation, the way parameters are.*

### 11.7 What this deliberately is not

Not OAuth, not sessions, not a user model. No token hashing at rest (the table holds secrets as given: hash before you add them if
the secret should not sit in memory, and compare hashes). No expiry or revocation (restart, or a table the application edits). Basic
auth, API keys in a header other than `Authorization`, and mTLS are not here; the declaration has bearer schemes only (§8).

### 11.8 Open questions

* Whether a scheme should be able to carry scopes inside one token (a list on the table entry), instead of one scheme per scope.
* Whether `guard` should run inside `dispatch` for an API whose every operation is declared (one call instead of two) once the order
  question of §11.4 has been looked at against a real service.

### 11.9 What was shown, and what building it found

* **Unit tests (`tests/web_test.cho`, five new, 19 in all):** an open operation and an undeclared one pass with no credential and with a
  garbage one; no header, `Basic`, `Bearer` with nothing after it and `BearerAAA` are the plain 401; a token nobody holds, one byte
  short of a real one, one byte longer and one in the wrong case are `invalid_token`; a token held for another scheme is the 403 (and
  a token for no listed scheme at all, `reader`, too); any one of two alternatives opens `/b`; a secret held for two schemes opens what
  either opens; the word `bearer` in any case, several spaces, trailing white space and a lower-case header name are read; the
  document's default applies, `no_auth` and an operation's own `require` beat it; `log_line` leaves the query out, reads the status
  from the response and cuts a 281-byte path to 200.
* **Mutations.** Ten changes to `guard`, `bearer`, `same_secret` and `log_line` were tried: the scheme check skipped, the length
  not compared, the word's case compared, trailing white space kept, the 403 as a 401, an undeclared operation closed, only the first
  token read, the path cut moved, the space after the word not required, and the `invalid_token` flag inverted. *Corrected (§12.5): this
  bullet first said all ten were caught. The script that ran them decided "caught" by looking for the word `error` in the output, and one
  existing test is called `..._and_the_error_response`, so every mutation looked caught. Run again with the test run's own result: nine
  fail a test, and one survived, "trailing white space kept": `http.parse` already takes it off a header's value, so the code that trimmed
  it did nothing and has been removed (`bearer` says so).*
* **On a socket (`tests/guarded_e2e.py`, nine tests, in CI):** `examples/guarded` with two schemes. Every status it answers is a status
  the served document declares for that operation (401 and 403 are declared with `respond_problem`); the document's `security`
  entries say what the gate does; the log has the path and never a query string or a token (the test puts a token in a query).
* **Authority.** `docs/authority-guarded.json` pins the report of `examples/guarded` with `scripts/check-authority.sh` (`EXAMPLE=guarded`):
  `args`, `clock`, `conn_*`, `err_write`, `heap`, `net_in`, `poll` and no foreign symbol, the same effects as `users`. Adding `web.guard`
  to `web` did not change the report of `users`, which does not call it.
* **What it costs, measured:** `GET /report` with a valid token against `GET /health`, same service, one core, six alternating runs
  of four seconds each, access log on (stderr): the open read is 111,000 a second (median), the guarded one 105,000, about 5% slower,
  which is the size of the noise between runs of the same request (103,000 to 115,000 for the open one). One VM. The service has six
  operations; with thousands the unindexed scan of §11.6 would show. Not measured.
* **`log_line` was first written in microseconds.** `Clock` reads milliseconds (`clock_ms`); a line that said `us` would have been
  false in every digit it printed. It is milliseconds.
* **`token` first took the offset of the secret from the buffer's length**, which the language does not give for an owned buffer;
  `text_add` already returns the offset and was used instead.
* **The old caution in `requirements`' comment** (an operation the document says nothing about "should not read as open") is not what
  `guard` does, and §11.2 says why: a gate that disagrees with its own published document is the failure. It is kept as advice: use
  `default_require`.
* **The package store was republished** (`.cancho-vcs`), as every change to the module `web` needs.
* **Not done:** the server reads a request's body before `dispatch` runs, so an unauthenticated request costs what any request costs up
  to that point. Rate limiting is not here. `users`, `users_pg` and `users_threads` declare no security and do not call `guard`.

## 12. Defaults declared once

Status: **built** (`web.default_int`, `web.default_bool`, `web.default_text`, and `web.has_default`, `web.default_of`, `web.default_text_of` to read them back; the three example services use it for `limit`). Negative and text defaults were added afterwards (§12.6). §12.5 says what was shown.

### 12.1 The problem

§9.3 left it open on purpose: a parameter that is absent has a slot of `(0, 0)`, and the handler says what that means. `examples/users` wrote
`var limit = default_limit(); if web.present(args, limit_slot) { limit = ... }` and the document said nothing about the 20. A client reading
`/openapi.json` could not learn that `limit` defaults to 20, and the 20 lived in three services' code, not in the declaration. It is the
same shape as the problem of §8 and §9: a fact about the API that is true in the code and silent in the document.

### 12.2 Decision: the default is part of the parameter, and the slot holds it

    api = web.query_param(heap, api, op_list, "limit", limit, false);
    api = web.default_int(heap, api, schema, op_list, "limit", 20);

* **`dispatch` puts the default in the slot** of a request that does not send the parameter: `int_arg` reads 20 and the handler has no
  `if`. **`present` stays false** (the slot's second int is 0): "the client did not send it" is still a fact a handler may want, and it is
  not erased by a default.
* **The document writes it** as the parameter schema's `default`, an integer or a boolean. Components and `$ref`s get the `default`
  beside the `$ref` (allowed in OpenAPI 3.1).
* **A default is an integer, a flag or a text** (*corrected: it was first a non-negative integer or a flag only; §12.6*). The value is kept
  in the parameter record's `required` field, which was `0` or `1` and is read as `== 1` for "required" everywhere, so nothing was widened.
  An integer is zigzag-coded in it, so a negative one fits; a text is a record of its own, which the field points at. A text default is not
  in the slot (a text slot is where the value is in the request) and is read with `default_text_of`.
* **Misuse is ignored, and can be read back**, as `require` on an operation that does not exist is: `default_int` does nothing if the
  parameter does not exist, is required, is a path parameter, is of the wrong kind (not an integer node, for `default_int`; not
  a boolean node, for `default_bool`), or if the value breaks the node's range, length or choices (the schema is passed to check it: a default the
  validator would refuse is a document that contradicts itself). `web.has_default(api, op, name)` says whether it took, so
  a test, or a start-up check, can fail loudly where the declaration silently did not. (`default_of` first answered -1 for none; with negative
  defaults -1 is a value, so it answers 0 for none and `has_default` is how to ask.)
* **A default does not excuse a bad value** (`?limit=0` is still a 422), a repeated key, or a missing required parameter: it applies to a
  parameter that is absent and not required, nothing else.

### 12.3 What it deliberately is not

No defaults for request bodies (a schema's own `default` keyword is not in `cancho-schema`), no computed defaults, and no default for a
header that a client is expected to send. A header parameter can have one (it is optional); the example services do not use that.

### 12.4 Open questions

* Whether a text default should be placed where the handler can read it without an `if present` (it cannot be in the slot, §12.6).
* Whether `default_of` should be an assertion helper (`web.expect_default`) so a service can say "this must have taken" in one line.

### 12.5 What was shown

* **Unit test (`tests/web_test.cho`, one new, 20 in all):** the default is in the slot of a request that omits the parameter and `present`
  says it was not sent; a sent value, including one equal to the default, is the value and `present`; `?limit=0` and a missing required
  parameter are still refused; a text node, a required parameter, a value outside the node's range (10 on 0..9), a negative value, an
  unknown parameter and an unknown operation are all ignored and read back as -1; the document writes `"default":20` and `"default":true` and
  nothing for the parameters without one.
* **The three services use it** (`default_limit()` is gone from each) and their served documents differ from the committed ones by that one
  line (`"default": 20`, which is also committed). The `users` suite (35 tests; 8 need PostgreSQL) passes, and the `users_pg` suite passes
  blocking and with a pool of 4; Schemathesis, which generates its requests from the document, runs with the default in it.
* Schemathesis reports a few cases as "errored" in some runs (1 to 3 of about 730) with "No issues found", also before this change; those
  are cases the tool could not send (it reports that it cannot put a NUL byte in a header), not answers of the service. Not investigated further.
* **What it costs, measured:** `GET /users` (the page, with no `limit`, so the new branch runs) on the `users` service built from `main`
  against the one built with defaults, one core, alternating, six rounds of four seconds. Medians 65,700 a second before and 64,600 after, about
  2% lower; the ranges overlap (64,300 to 70,300 before, 62,400 to 66,900 after) and the machine moves by about that much. One VM. Not
  distinguishable from free by this measurement, and not shown to be free either.
* **Mutations (corrected in §12.6).** Nine changes were tried, then 22 more with the corrected script (§12.6); see there.

### 11.10 Authority is pinned for every example service

`scripts/check-authority.sh` took only `users`; `EXAMPLE=<name>` now pins any of them (all of `examples/<name>/*.cho` is analysed), and CI
checks `users`, `guarded`, `users_pg` and `users_threads`. What the reports say, as pinned (by the compiler CI builds with): none reaches a foreign
symbol, and none is bounded: each reports `net_in("")` unbounded, which it is (the port is read from the command line, so the capability cannot name it), and
`users_pg` also `net_out("")`, the database host being an argument. `users_pg` is the only one with `net_out` (the database) and `fs_read("/dev/urandom")` (the nonce of its login),
whose label says `"confinement": "lexical"` (the compiler's word for a path compared as text, `cancho/docs/authority.md`); `users_threads` is the only
one with `conc` (its threads). That the one with a database can read exactly one file, and which, is the kind of fact the pin is for. A new pin of
the compiler can change a report without changing a program (the `confinement` key came that way, with `cb0d734b`); the diff is read and committed like any other.

### 11.11 What the gate of a real service showed (`cancho-hooks`, `src/authz.cho`)

`cancho-hooks` is the service §8's `require` came from (26 routes, three token scopes) and it has its own gate, written before `web.guard`. Reading it
against §11 (not changing it: that is another repository's decision) found:

* **It fails closed where `guard` follows the document.** A route with no entry in its table needs the admin token, and a test lists every
  operation the declaration makes and fails if one has no scope. §11.2 chose "an undeclared operation is open, as the document says", and that
  is the weaker default for a service that has an opinion. Both are right for different services, and the test they wrote is the mechanism: the
  declaration can be asked which operations nobody decided about. That is `web.next_undecided(api, after)` (new here): the first documented
  operation after `after` that is not open and has no alternative of its own or by default; 0 if none. `examples/guarded` asks it at start-up
  and refuses to run (exit 5) while it answers anything but 0, so it fails closed without `guard` changing what it enforces. Internal routes
  are not asked about.
* **Its hierarchy (admin satisfies read and ingest) is already expressible**: register the admin secret for each scheme (`web.token` of one
  secret under several schemes opens what any of them opens, §11.3). No `implies` is needed.
* **It leaves a scope open when its token is not configured** (a development service needs none), and `production = 1` refuses to start
  without them. `guard` has no such mode: an operation that requires a scheme nobody holds a token for is a 401 for everyone. A development
  mode that opens it would be a way for a missing configuration to become an open service; the cheaper answer is for the service to read its
  configuration and, in development only, not call `guard`. Not built; the question stays open (§11.12).
* **It compares every byte of the longest token there can be**, whichever differs first. `guard` compares the bytes of the presented one against
  each secret, cycling a short secret: the time follows what the client sent, not the secret's length or content. Neither is constant-time.
* **Not tried**: moving `cancho-hooks` onto `guard`. It is a 24,000-line service with its own tests for its gate.

### 11.12 Open questions, added

* Whether a development mode for unconfigured schemes belongs in `web` or stays the service's decision (§11.11).

(`next_undecided`: one unit test with six assertions and the default-API case; four changes to it, each caught (checked again with the corrected script of §12.5): the internal routes asked about, `no_auth`
ignored, alternatives ignored, the search starting at `after`. The refusal to start was seen by hand, not by a test: `guarded` built with one
`require` removed exits with status 5 and does not print `listening`.)

### 12.6 Negative and text defaults, and a mutation script that did not work

* **Built.** `default_int` takes a negative value if the node allows it (`-3` on `-10..10`; `-11` is refused); `default_text` takes a text
  the node accepts (its length, its choices, no NUL) and `default_text_of` reads it; the document writes `"default": -3` and `"default": "asc"`,
  with a text escaped (`"a\"b"`). Two unit tests cover it (22 in all): the slot of a negative default, the absent slot and `present` of a text
  default, a choice that is not one of the node's, an empty text and a too long one, a text on an integer node, a text on a required parameter,
  and the document for each.
* **The mutation checks of §11.9 and §12.5 were wrong, and are corrected here.** The script that ran them decided a mutation was caught if the
  word `error` appeared in the test output, and an existing test is named `test_security_schemes_..._and_the_error_response`, so every mutation looked
  caught. Re-run with the exit status and `FAILED` (28 mutations of `guard`, `bearer`, `next_undecided` and the defaults): 25 fail a test,
  one did not compile (a bad mutation, replaced by another), and **two survived**: "trailing white space kept", which was dead code
  (`http.parse` trims it; the code is removed, §11.9), and a text default accepted on a *required* parameter, which had no test (it has one now,
  the parameter `must`). With those two dealt with, the final run of 27 mutations has every one caught. The mutation lists of §9.10 (twenty on
  `dispatch`) were run by older scripts that read the result lines (`FAILED` and `test result`), not the word `error`, and are not in question.
* **Not done:** a way to read a text default without `present` (§12.4).

### 11.13 The size of the API mattered to `guard`, and now does not

`benches/guard_scale.sh` runs `examples/guarded` with 0, 200 and 2,000 more operations (each needing `admin`; `guarded <port> <admin> <ingest> <n>`),
alternating the sizes over five rounds of four seconds, server on core 0. A gated read (`GET /report` with the admin token), requests a second, median:

| more operations | before (security records scanned) | after (chained) | an open read, after |
|---:|---:|---:|---:|
| 0 | 61,900 | 65,400 | 66,900 |
| 200 | 45,100 | 62,300 | 67,700 |
| 2,000 | 15,900 | 64,400 | 69,600 |

The scan made a gated read 27% slower with 200 more operations and 74% slower with 2,000; the open read was not affected because its `no_auth` record
comes early. §11.6 had guessed this ("would show") and §11.9 had measured only the six-operation API, where it did not.

* **What changed.** An operation's record keeps, in its last field, where its first security record is; the security records of one operation
  are a chain through their field 7; the document's default security is a chain whose head is the second int of a first, placeholder pair in
  `Api.index` (operations are at `2 * op` now, not `2 * (op - 1)`). `is_open`, `requirements`, `requirement` and the document writer walk the
  chains. Declaring is still O(1) a call for the first record of an operation and O(its alternatives) after.
* **Shown.** The 22 unit tests, unchanged, pass; the served documents of `users` and `users_pg` are byte-identical; the four end-to-end suites
  pass; eleven mutations of the chain code (the head never set, the tail never linked, the default head not stored, the default count doubled,
  the wrong field read, `no_auth` ignored, the default order shifted, the document without alternatives or without the default, the operation
  index off by one) are each caught by a test or by the test run hanging, which the script counts as caught (a broken chain is a loop that does not end).
* **Not done:** the other record kinds are still scanned (`respond`, `body`, notes); `guard` and `dispatch` do not read them.

## 13. An API whose shapes are not this layer's: its error form, and a streamed answer

Status: **built** (2026-11-28; designed first, §13.5 says what was shown). Marks as elsewhere; a sentence that turns out false is corrected here, in place.

### 13.1 What is asked for

`cancho-gpu` serves language models over the APIs their clients already speak: OpenAI's chat completions (`/v1/chat/completions`,
`/v1/models`) and the `/api/generate` that `cancho-code`'s agent sends. Today it does so with two servers written by hand on
`tcp_listen`, one a model, with every route, refusal and key check written twice (`cancho-gpu/docs/one-server.md`). One front written
with this layer would declare the routes once and hold the key with `web.guard`; two things stop it **[read]**:

1. **The layer's own refusals are `application/problem+json`** (`answer_problem_with`: the 404 of no route, the 422 of parameters, and
   `unauthorized` and `forbidden`; the 405 is `{"error":"method not allowed"}`). An OpenAI client reads `{"error": {"message": ...}}` and
   `cancho-code`'s agent `{"error": "..."}`; neither reads a problem document. `respond_error` (§8) only *documents* an `Error`
   component; nothing the layer answers is in that shape.
2. **A streamed answer cannot be declared** (§10): `respond` writes `application/json` with a schema. OpenAI's `stream: true` is
   `text/event-stream`. `http.server` can stream on a socket server (`cancho/docs/http-server.md` section 14, built); the layer can say
   nothing about it.

### 13.2 The design

* **An error form is data**, like the tokens of §11: `error_form(heap, api, op, content_type, template)` declares the body of every
  refusal the layer writes for `op` (`op` -1: the API's default, for the 404 of a path that names no operation and the 405), a JSON
  value with `$` where the message goes, inside a string (and, since §15, `${status}` and `${errors}` where a value goes). OpenAI's: `{"error":{"message":"$","type":"invalid_request_error","param":null,"code":null}}`;
  `/api/generate`'s: `{"error":"$"}`. Without one, the layer answers as it does now, byte for byte (the users documents and suites are
  the check). The message is the problem's `detail` ("no such route", "send Authorization: Bearer <token>", ...); for a 422 it is the
  errors as one sentence, `/query/limit: must be at most 100; /header/x: is required`, and `${errors}` lists them one by one (§15). No
  callback: the template is text, and the layer does the escaping, so an application cannot write an unescaped message into a body.
* **The refusals read the form of their operation.** `dispatch` knows the operation (or the path, for a 405); `guard` takes the
  operation already. `unauthorized` and `forbidden` keep their signatures and answers (an application that calls them directly is
  unchanged); `guard` calls versions that read the form.
* **A streamed response is declared**: `respond_stream(heap, api, op, status, description, media_type, node)` writes
  `content: {<media_type>: {schema: <node>}}`, where `node` is one event's schema (-1: none). Nothing about the stream is checked at run
  time: the layer has no hand in the bytes `http.server`'s `stream` sends, and saying otherwise in the document would be a claim. Two
  helpers frame what the application sends, so that no application writes the chunked framing by hand: `stream_head(heap, out, status,
  media_type, keep)` (the head, `Transfer-Encoding: chunked`) and `chunk(heap, out, bytes)` (`<hex length>\r\n<bytes>\r\n`; an empty
  `bytes` is the last chunk).

### 13.3 Held to (fixed before the code)

* **Nothing changes without a form**: the 22 unit tests unchanged, the served documents of `users`, `users_pg` and `guarded` byte for byte.
* **Unit tests** in `tests/web_test.cho`: each refusal (404, 405, 422 with one and with several errors, 401 without and with a bad token,
  403) with the default form, with an operation's own form, and with none; a message with a quote, a backslash and a newline is escaped;
  the document of an operation with `respond_stream` (with a node and without), derived by hand; `chunk` of 0, 1 and 4,096 bytes and the
  last chunk; `stream_head` with and without keep-alive.
* **Mutants** of the new code, each caught: the form ignored, the default used where the operation has one, the message not escaped, the
  `$` not replaced, the 422 sentence cut after its first error, the chunk length in decimal, the last chunk missing its blank line.
* **A service that uses both**: `cancho-gpu`'s front (its own repository, its own tests), which is what the design is for.

### 13.4 Not in it

Checking a stream's events against their schema; a streamed *request* body (§10); a 405 in an operation's form (a 405 names a path,
not an operation, so it has the API's default).

### 13.5 As built, and what was shown

* `error_form`, `respond_stream`, `stream_head` and `chunk` in `src/web.cho`; `dispatch` and `guard` answer in the form of the
  operation (`answer_refusal`, `refuse_unauthorized`). `unauthorized` and `forbidden` are unchanged.
* **Five new unit tests** (27 in all, the 22 unchanged and passing): every refusal of `dispatch` with the default form, an operation's
  own form and none (`test_an_error_form_shapes_the_refusals_of_dispatch`, `test_a_form_of_one_operation_leaves_the_rest_as_they_were`),
  with a key made of a quote and a backslash escaped in the message; `guard`'s 401s and 403 in both forms
  (`test_guard_answers_in_the_form_of_the_operation`); the document of a streamed response with and without an event's schema
  (`test_a_streamed_response_is_documented`); chunks of 0, 1, 15 and 4,096 bytes and both heads (`test_a_chunk_and_the_head_of_a_stream`).
* **Mutants, 11, each caught by a test:** the form ignored, the default taken where the operation has its own, the message not escaped,
  the `$` left in, the 422 sentence cut after its first error, the chunk length in decimal, the last chunk without its blank line, the
  405 without the form, `guard`'s 403 in the default form, the streamed response left out of the document, its schema left out.
* **Nothing changed without a form:** `examples/users`' served document is the checked-in `openapi.json` byte for byte, and
  `tests/guarded_e2e.py` passes (9 tests). `tests/e2e.py` was not run here (Schemathesis is not installed on this machine; CI runs it).
* The store is republished (`scripts/publish.sh`).
* **A text default and a form are different records.** They shared the tag 12, and `form_of` takes the record of tag 12 whose second
  int is the operation; a text default's second int is its parameter's record index, a multiple of 8. So in an API whose parameter at
  record 8 has a text default, operation 8 had a "form" with an empty template, and its first refusal trapped (a 422 for a bad
  parameter: a request could stop the server). A text default is tag 15 now; `test_a_text_default_is_not_an_error_form` is that API (it
  trapped before the change, and passes after it).

## 14. An API mounted under a path prefix

Status: **built** (designed first; §14.5 says what was built and shown).

### 14.1 What is asked for

One server that serves a static site at `/` and an API under `/api/`: `GET /` is a page, `GET /api/items` is an operation. Today it
cannot be written with this layer **[read, `src/web.cho`]**: `dispatch` routes `http.path(request, table)`, the whole path as sent, so the
API would have to be declared with the prefix in every pattern (`/api/items`, `/api/items/:id`). Then the prefix is written once per
operation instead of once, the document's `paths` carry it (a client generated from the document has it baked in), the same declaration
cannot be served at the root in one deployment and under `/api` in another, and every request that is not the API's (`/index.html`) is
answered by `dispatch` with its own 404, so the application never sees it. `find` takes the path from its caller, so a service that
routes with `find` can strip a prefix itself, by hand, and the document still says nothing of it.

### 14.2 The design

* **The API is declared without the prefix**, as now (`/items`, `/items/:id`), and **mounted** at start-up:
  `mount(heap, api, "/api")`. The prefix is chosen when the server starts (read from its command line, say), not written into the
  declaration. It is kept on the `Api`, so `dispatch` and `openapi` read the same fact and cannot disagree. *Choice:* a prefix passed
  to `dispatch` on each call and again to `openapi` was the other way; it would let the two be given different prefixes.
* **What a prefix is.** Empty (the root: what every service has today), or `/` followed by one or more segments, each of letters,
  digits, `-`, `.`, `_` and `~` (RFC 3986's unreserved characters), separated by single `/`, with no `.` or `..` segment and no `/` at
  the end: `/api`, `/v1/api`. Anything else (`api`, `/api/`, `//api`, `/a b`, `/%61pi`, `/a/../b`, `/`) is **ignored**: the `Api` is
  unchanged, as a default that cannot be taken is (§12), and `mounted(api)` reads back the prefix that took (empty for none). A later
  `mount` replaces an earlier one; `mount(heap, api, "")` puts the API back at the root.
* **Under or not.** A path is the API's when it begins with the prefix and the next byte is `/`: `/api/items` is, and so is `/api/`;
  `/apix/items`, `/items` and `/api` itself are not. The comparison is of bytes as sent, as `route.find` compares a pattern
  (`/%61pi/items` is not under `/api`). With no prefix every path is the API's. `under(api, path)` answers where the routed part begins
  (0 with no prefix, the prefix's length when the path is under it) or -1, for a service that routes with `find`:
  `find(api, method, path[at..len(path)], params)`.
* **`dispatch` strips the prefix before routing** and routes the rest (`/items`): the 404 of no route, the 405 (its `Allow` is the
  stripped path's), the 422 of a parameter and the slots are what they would be at the root. A path parameter's slot and a text slot
  are still offsets into the request head (§9.3), so the prefix's length is added where a path value is found.
* **A request outside the prefix is not the API's.** `dispatch` answers `not_mine()` (-2), writes nothing to `out` and does not look at
  the method, the query or the headers: the application answers it (a file, its own 404). This is the one new answer of `dispatch`; an
  API that is not mounted never gets it, so a service that does not call `mount` is unchanged.
* **The document says where the API is.** With a prefix, `openapi` writes `"servers":[{"url":"/api"}]` after `info`. OpenAPI 3.1.0 says
  a Server Object's `url` "MAY be relative, to indicate that the host location is relative to the location where the OpenAPI document
  is being served", and that each path "is **appended** (no relative URL resolution) to the expanded URL from the Server Object's `url`"
  (`versions/3.1.0.md` of the OpenAPI-Specification repository, the Server Object and the Paths Object, read 2026-12-08); `/api` is a
  relative reference that keeps the document's host, and `/api` + `/items` is `/api/items`. Without one, nothing is written, which the
  same text says means a server of `/`: the document is byte for byte what it is now.
* Not changed: `find`, `allowed` (both take the path from the caller), `guard` (it takes the operation), `log_line` (it logs the path as
  sent, prefix included). A `Location` the application writes is the application's: it reads the prefix with `mounted`.

### 14.3 Held to (fixed before the code)

* **Nothing changes without a mount**: the 27 unit tests unchanged and passing; the served documents of `users` and `users_pg` are the
  committed ones byte for byte; the four end-to-end suites and `tests/guarded_e2e.py` pass.
* **Unit tests** in `tests/web_test.cho`, on the API the dispatch tests use, mounted at `/api`: a route found under the prefix with its
  slots (an integer, a text slot's offsets, a header, two path parameters), the same path without the prefix not the API's, `/apix/...`
  and `/api` not the API's (and `out` untouched for each), `/api/` and `/api/nope` the layer's 404, a wrong method its 405 with `Allow`,
  a bad query value and a bad path value its 422 with `/query/...` and `/path/...`; what `mount` takes and ignores, `mounted` and
  `under`; the document with a prefix (`servers`) derived by hand, and without one unchanged.
* **On a socket**: an example that serves a page at `/` and the API under the prefix from its command line, and an end-to-end test of
  it: the page, the API's answers, the requests that are not the API's answered by the application, and the API's own document held to
  OpenAPI 3.1 with every answer conforming to it.
* **Mutants** of the new code, each caught by a test: the `/` after the prefix not required, the prefix not stripped, the prefix's
  length not added to a path value's offset, `not_mine` answered as `answered`, `servers` not written, a bad prefix taken.

### 14.4 Not in it

Several APIs, or one API under several prefixes, in one `Api` (an application can hold two `Api`s and ask each); a prefix with a
template (`/{tenant}/api`); serving the static files (the application's, as said); a redirect from `/api` to `/api/`.

### 14.5 As built, and what was shown

* `mount`, `mounted`, `under` and `not_mine` in `src/web.cho`; `dispatch` strips the prefix (`under`) and adds its length where a path
  value is found (`check_param`'s `base`); `openapi` writes `servers`. The prefix is a record (`14`, its text) whose index is the first
  int of `Api.index`, the pair that is not an operation, so reading it is one lookup and `Api` kept its fields.
* **Unit tests, six new (the 27 before them unchanged and passing):** `test_a_mounted_api_routes_the_rest_of_the_path` (ids and slots under
  `/api`: a text slot at 37..42 where it is 33..38 at the root, a header at 44..47, `%35` decoded, two path parameters of one and two
  digits), `test_a_mounted_api_leaves_other_paths_to_the_application` (`/items`, `/items/5`, `/apix/items`, `/api`, `/api?limit=0`, `/`,
  `/ap/items`, `/API/items`, `/%61pi/items` and a `POST` outside: `not_mine` with `out` empty; `under`), `test_a_mounted_api_answers_its_own_refusals`
  (404 for `/api/nope`, `/api/` and `/api/api/items`, 405 with `Allow: GET`, 422 for a query value, a path value and two path values),
  `test_what_mount_takes_and_what_it_ignores` (five taken, eleven ignored), `test_an_api_mounted_back_at_the_root_is_as_before` and
  `test_the_document_of_a_mounted_api_names_its_server` (derived by hand, with `servers` and, mounted back at the root, without).
* **On a socket:** `examples/mounted` (`mounted <port> [<prefix>]`: `/health`, `/items?limit=`, `/items/:id` and the document, a page at
  `/`) and `tests/mounted_e2e.py`, 7 tests: two copies, one at `/api` and one at the root; every answer of the API checked against its
  document; `/items`, `/items/3`, `/health`, `/apix/items`, `/api`, `/api?limit=0`, `/%61pi/items`, `/openapi.json` and `POST /items`
  answered by the application; the document valid OpenAPI 3.1 with `servers: [{"url": "/api"}]`; four prefixes refused at start (exit 2);
  and Schemathesis, from `/api/openapi.json` (527 and 563 generated cases in the two runs made here, none failing). **Schemathesis reads the relative `servers` as this section does:**
  with `servers` left out (a mutant), it sends `/items` and fails on the application's plain-text 404.
* **Nothing changed without a mount:** `tests/e2e.py` (35 tests, 8 skipped without PostgreSQL), the same with `USERS_PG=1`, blocking and
  with a pool of 2, and `tests/guarded_e2e.py` (9) pass, the served documents of `users` and `users_pg` byte for byte the committed ones.
  The authority reports of the four services are unchanged; `examples/mounted`'s is pinned (`docs/authority-mounted.json`: no file, no
  foreign symbol).
* **Mutants, 13, each caught by a unit test:** the `/` after the prefix not required, the prefix not stripped, its length not added to a
  path value, `not_mine` answered as `answered`, `servers` not written, any prefix taken, a `..` segment taken, an empty segment taken, a
  byte outside the set taken, the 405's `Allow` of the whole path, `mount(heap, api, "")` not clearing, the prefix itself taken as under
  it (a trap: `path[n]` past the end), and `under` answering -1 with no mount.
* **What it costs** was not measured. Per request it adds one read of `Api.index` and, for a mounted API, one comparison of the prefix's
  bytes.
* **The module is two files now.** `src/web.cho` had passed 2,000 lines (2,240); the document writer moved to `src/openapi.cho`, which
  declares the same module (cancho `docs/modules.md` §3.2). `cancho vcs publish` takes one file, so `scripts/publish.sh` publishes the two
  joined, and `scripts/check-authority.sh` and the unit tests take `src/*.cho`.

## 15. A request body judged by the layer, and refused in the API's own error shape

Status: **built** (designed first; §15.5 says what was built and shown). A new section rather than more of
§13: §13 gave the refusals the layer *already wrote* a shape; this adds a refusal the layer did not write at all (the body's), a form that
can carry the errors as a list, and a form that the document describes. §13's form is what it extends, and §13.2 points here.

### 15.1 What is asked for

An application whose errors already have a shape of its own (`{"error": "<message>"}`, `{"error": {"code": ..., "message": ...}}`) should
be able to move onto this layer route by route without its clients seeing two shapes. Three things stop it **[read, `src/web.cho`,
`examples/users/users.cho`]**:

1. **The layer does not judge a body.** Every example does it by hand (`examples/users`' `create`: the `Content-Type`, `json.parse`,
   `schema.validate`) and writes `application/problem+json` for the 415, the 400 and the 422, so a body refusal is problem+json whatever
   form the API declares (§13 covers `dispatch`'s 404, 405 and 422 of parameters, and `guard`'s 401 and 403; nothing else).
2. **A form has one hole, the message.** A 422's errors become one sentence (`/query/limit: must be at most 100; ...`); a shape with a
   list of errors, each with where it is, cannot be written, nor one that carries the status.
3. **The document does not know the form.** `respond_problem` documents problem+json, which an operation with a form does not answer;
   `respond_error` documents `application/json` with a component `Error`, a schema node the application writes again, by hand, beside the
   template it already wrote, so the two can disagree, and its media type is not the form's.

The 413 of a body too large is not the layer's: `http.server` answers it, in its own `{"error": ...}`, before the request is handed to
the application **[read, `cancho/packages/http-server/server.cho`, `refuse_with`]**, so neither `dispatch` nor the application sees it.

### 15.2 The design

* **`check_body(heap, api, sc, op, request, table, body, tape, slots, errs, out, keep) -> (out, bool)`** judges the body of `op` against the
  node `body` (or `optional_body`) declared for it, in this order: the `Content-Type` is `application/json` (any case, parameters allowed:
  `application/json; charset=utf-8`), else **415**; the body parses (`json.parse`), else **400**; it is a value of the node
  (`schema.validate`), else **422** listing every error. `true`: the body is good, `tape` holds it and `slots` its fields (as
  `schema.validate` leaves them), `out` is untouched. `false`: `out` holds the whole answer. `tape` (`json.tape_len(body)` ints),
  `slots` (`schema.slot_count`) and `errs` (`schema.errors_len(n)`: how many errors are listed) are the caller's, as `dispatch`'s tables
  are: the handler reads the values from them afterwards, and a tape too small for the body is the 400 `json.parse` answers for it.
  An operation that declared no body has nothing to judge (`true`, nothing parsed); an empty body where the body is optional is good
  (`slots` all -1).
* **Without a form, the answers are the ones `examples/users` writes today, byte for byte:** the 415 is
  `{"type":"about:blank","title":"Unsupported Media Type","status":415,"detail":"send Content-Type: application/json"}`, the 400 has the
  `detail` `<json.error_message> at byte <n>`, and the 422 is `schema.problem` (`count` and every stored error with its pointer, code and
  detail), all `application/problem+json`. *Choice:* the example's bytes, so that a service can replace its hand-written check with this
  call and its clients see nothing change.
* **With a form, every refusal is in it:** the operation's own form, else the API's default (§13), with the same information a client
  of the problem document gets: the status, a message (the 415's and the 400's `detail`; for a 422, the errors as one sentence, as §13's
  422 of parameters), and the list of errors, each a JSON Pointer and its message (and code). An error at the body's root (a body that
  is an array where the node is an object) has the pointer `""` (RFC 6901's root) in `${pointer}` and in problem+json, and is named
  `body` in the sentence: `body: has the wrong type`, not `: has the wrong type`. *Choice:* the sentence's, in this layer, because
  `cancho-schema` writes the pointer and no sentence (`schema.pointer`, `schema.problem`); not `/`, which is the pointer of a member
  named `""`; not left out, because a root error can stand beside others (an array's `min_items` or `max_items` is recorded and its
  items are still checked) **[read, `cancho-schema/src/schema.cho` at `SCHEMA_REV`, `pointer`, `problem`, `check`]**, and every other
  pointer begins with `/`, so the word cannot be read as one.
* **Two more holes in a form, and the form of one error.** A form's template is a JSON value. `$`, inside a string, is the message (as in
  §13; every `$` is, so a template may say it twice). Two holes stand where a value stands, outside any string: `${status}`, the status
  as a number, and `${errors}`, the list of errors as a JSON array (`[]` for a refusal that has none: the 404, the 405, the 401, the 403,
  the 400 and the 415). Each error in the list is written by **`error_item(heap, api, op, template)`** (`op` -1: the API's default),
  a JSON value whose strings may hold `${pointer}` (where: `/query/limit`, `/path/id`, `/header/X-Trace`, `/name`, `/tags/0`), `$` (its
  message: `is too short`) and `${code}` (its code: `min_length`). Without one, an error is `{"pointer":"${pointer}","message":"$"}`.
  The text that fills a string hole is escaped by the layer (no callback, as in §13).
* **A template that is not one is refused at declaration.** `error_form` and `error_item` trap, at start-up, on a template that is not a
  JSON value once its holes are filled, on `${status}` or `${errors}` inside a string or in an item, on `$` outside a string, on a `${`
  that is none of the holes, and (a form) on one with no `$` (as now). `form_takes(template, item)` answers whether a template would be
  taken, for an application that reads one from its configuration and would rather not trap.
* **The document describes the form: `respond_refusal(heap, api, op, status, description)`** declares a response that is a refusal the
  layer writes for `op`. Without a form for `op` it is written as `respond_problem` writes it, byte for byte (`{"$ref":
  "#/components/responses/Problem"}`). With one it is `{"description": ..., "content": {<the form's media type>: {"schema": <S>}}}`, where
  `S` is the JSON Schema of the template: an object is `{"type":"object","properties":{...},"required":[every key],
  "additionalProperties":false}`; a string with a hole is `{"type":"string"}`; a string, a number, `true`, `false` or `null` with none is
  `{"const": <it>}`; `${status}` is `{"const": <this response's status>}`; `${errors}` is `{"type":"array","items": <the item's S>}`; an array
  is `{"type":"array","prefixItems":[...],"minItems":n,"maxItems":n}`. *Choice:* derived from the template, not declared as a schema node:
  the template is what the layer writes, and a second declaration of the same shape is one that can disagree with it (problem 3).
  `respond_error` and `respond_problem` are unchanged.
* **One shape per operation.** `dispatch`'s 422 of a parameter and `check_body`'s 422 of the body read the same form and the same item,
  so a client of an operation sees one shape whichever part of its request was wrong.
* **Records:** an item is `16, op, template_off, template_len, 0, 0, 0, 0`; a refusal response is a response record (`3`) whose node is
  -5. The refusal writers (`error_form`, `error_item`, the template's holes, `answer_refusal`, `check_body`) move to `src/refusals.cho`, a
  third file of the module, so that `src/web.cho` stays under 2,000 lines; the derived schema is the document's, in `src/openapi.cho`.

### 15.3 Held to (fixed before the code)

* **Nothing changes without a form, or with a form that uses no new hole:** the 34 unit tests unchanged and passing; the served
  documents of `users` and `users_pg` the committed ones byte for byte; the end-to-end suites (`tests/e2e.py` three ways,
  `tests/guarded_e2e.py`, `tests/mounted_e2e.py`) passing; the four authority reports unchanged.
* **Unit tests** in `tests/web_test.cho`: without a form, the 415 (no `Content-Type`, `text/plain`, `application/jsonx`), the 400 and the
  422 of `examples/users`' `NewUser` with four errors, compared with the bytes that example answers (the README's session), and good
  bodies (parameters in the type, its case, an empty optional body) with their slots; with a form, the same three refusals with
  `${status}`, `${errors}` and an item, an operation's own form and item against the API's and the built-in item, a key with a quote
  escaped in a pointer, a message said twice; a parameter refusal and a body refusal of one operation in one shape; `${status}` and an
  empty `${errors}` in the 404, the 405 and `guard`'s 401; what `form_takes` takes and refuses; the document of `respond_refusal` with a
  form (every kind of value above) and without one (the problem response), derived by hand.
* **On a socket:** a small example, `examples/formed` (`/notes`: a body and a path parameter, in one operation), run twice, with its form
  and without (`formed <port> plain`), and `tests/formed_e2e.py`: the bad JSON, a body with several errors, a wrong `Content-Type` and a
  parameter refusal in the declared shape, and the same requests as problem+json without it; every answer conforming to the served
  document; the document valid OpenAPI 3.1; Schemathesis from it, both ways. Its authority report pinned
  (`docs/authority-formed.json`) and the suite in CI.
* **Mutants** of the new code, each caught by a unit test and listed in §15.5.

### 15.4 Not in it

The 413 (above); a body that is not JSON (`check_body` is for a JSON body; a form's template is JSON); an error's count beyond the
ones listed (problem+json's `count`; a form has no hole for it); a form for `respond_error`, which keeps documenting the `Error`
component as it did; checking that what a handler answers in the form (its own 404, say) is what the document says, which stays the
contract test's job.

### 15.5 As built, and what was shown

* `check_body`, `error_item`, `form_takes` and the holes in `src/refusals.cho` (406 lines), with `error_form`, `form_of` and
  `answer_refusal`, which moved there from `src/web.cho` (1,765 lines now); `respond_refusal` in `src/web.cho`; the derived schema
  (`refusal_schema`, `derive`) in `src/openapi.cho`. `dispatch`'s 422 in a form is written from a list of (pointer, code) now, the same
  list `check_body` makes from `schema.pointer`, so the sentence and `${errors}` come from one place. `scripts/publish.sh` joins the
  three files; the store is republished.
* **Nothing changed without a form:** the 34 unit tests before this pass unchanged; `tests/e2e.py` (35 tests, 8 skipped without
  PostgreSQL; Schemathesis 663 cases), the same with `USERS_PG=1` (35; 608) and with a pool of 2 (35; 669), against a throwaway
  PostgreSQL 16; `tests/guarded_e2e.py` (9) and `tests/mounted_e2e.py` (7; 515) pass; the served documents of `users` and `users_pg` are
  the committed ones byte for byte (`tests/e2e.py` compares them); the five authority reports are unchanged.
* **Unit tests, seven new (41 in `tests/web_test.cho`):** `test_a_body_without_a_form_is_answered_as_before` (the 415 three ways, the
  400, the README's 422
  of four errors byte for byte, good bodies and their slots, an empty optional body, an empty required one, an operation with no body),
  `test_a_body_is_refused_in_the_form_of_its_operation` (an operation's own form and item against the API's, every refusal with its
  status and list, a pointer into an array and a key with a quote escaped), `test_a_parameter_and_a_body_refusal_of_one_operation_have_one_shape`
  (and the 404 and 405 with their status and `[]`), `test_the_built_in_item_a_message_twice_and_the_status_of_guard`,
  `test_what_a_form_and_an_item_may_be` (10 templates taken, 22 refused) and `test_a_refusal_is_documented_in_the_form_of_its_operation`
  (every kind of value, a key with an escape, two statuses, an operation's own media type, and without a form the document of
  `respond_problem` byte for byte) and `test_an_error_at_the_root_of_a_body_is_named_body_in_the_sentence` (an array, a string,
  `null` and a number where an object is wanted: `""` in problem+json, in an item and in the built-in one, `body` in the sentence). A
  `required` error is listed before the others of its object (`schema.validate`'s order), which the first expectation written here had
  the other way.
* **On a socket:** `examples/formed` and `tests/formed_e2e.py`, 12 tests, both copies (one of them a body that is an array: `body: has
  the wrong type` in the form, `""` in its list and in problem+json); Schemathesis 496 and 550 cases in the last run, none failing. **The served document is the contract:** with `respond_refusal` writing the problem response in spite of the form (a
  mutant), five of its tests fail and Schemathesis fails on both operations. `docs/authority-formed.json` is pinned (the same report as
  `mounted`'s: no file, no foreign symbol); CI runs the suite and the authority check.
* **Mutants, 44, each caught by a unit test** (run by a script outside the repository, which counts a mutant caught when `cancho test` exits non-zero): the content type not checked,
  `application/jsonx` taken, the type compared in its case, a body that does not parse not refused, the 400 without its byte,
  validation ignored, a body's 422 problem+json in spite of a form, an empty optional body judged, its slots left, an operation with no
  body judged, `${status}` not filled, `${errors}` always empty, the errors without commas, the declared item ignored, an operation's own
  form and item not preferred, an item's message its code's name, a pointer not escaped, the message not escaped, the sentence cut after
  its first error, a body error's pointer cut, a parameter error's pointer length lost, a parameter's errors not listed, `${status}`
  inside a string taken, `${pointer}` in a form taken, an unknown `${...}` taken, a hole outside a string taken, a template that is not
  JSON taken, a form without a message taken, an escaped quote read as the end of a string, a refusal without a form not the problem
  response, one with a form documented as the problem response, the status's `const` not the response's, `additionalProperties` not
  written, `required` left empty, a string with a hole documented as a `const`, the item of `${errors}` not described, the form's media
  type not written, an array's length not pinned, a key written as escaped, a number's `const` not its text, an error at the root not
  named `body`, every error named `body`, the first error named `body` (where its pointer begins read as its length), the root written
  as `/`. Two survived the first run
  (an unknown `${...}` in an item, and a bare `$` outside a string in a form that also has a message), each for want of a test; the
  tests are in `test_what_a_form_and_an_item_may_be` now and both are caught.
* **What it costs** was not measured: a refusal in a form scans the records for the form and the item; `check_body` on a good body is
  the example's own work (`json.parse`, `schema.validate`) plus one scan of the records for the body's node.
* **Not done:** `examples/users`, `users_pg` and `users_threads` still judge their bodies by hand (the same bytes); moving them is a
  change to the benchmarked service and was left out of this slice.


## 16. `OPTIONS` answered from the declaration

Status: **built** (designed first; §16.5 says what was built and shown).

### 16.1 What is asked for

A client may ask a resource which methods it has (`OPTIONS /items`), and a browser asks it before a cross-origin request that is not
"simple" (a CORS preflight). Today **[read, `src/web.cho`]** `dispatch` answers `OPTIONS` to a declared path as any method the path does
not declare: a 405 with `Allow`, which says the methods but refuses the question. And an application cannot answer it itself, through
the layer: `operation` takes only `GET`, `POST`, `PUT`, `PATCH` and `DELETE` (`method_code`), so `OPTIONS` cannot be declared.

### 16.2 The design

* **An `OPTIONS` request to a path the API has, under a method it has not declared `OPTIONS` for, is answered by `dispatch`:**
  `204 No Content` with `Allow: <the methods declared for the path>, OPTIONS`, no body, and `answered()`. The methods are
  `route.allowed`'s, in the order they were declared, as the 405's are.
* **The 405's `Allow` lists `OPTIONS` too** (`Allow: GET, OPTIONS`): `Allow` is the set of methods the resource supports (RFC 9110
  §10.2.1), and the layer now answers `OPTIONS` on every path it routes. This is the one change to an existing answer.
* **`OPTIONS` can be declared.** `operation(heap, api, "OPTIONS", "/items", "itemsOptions")` registers it as any other method (and
  `internal` too); the document writes it under the key `options`. `dispatch` then routes an `OPTIONS /items` to that operation like any
  other: its parameters are judged and the handler answers it. The 204 of the layer is only for a path without one; `Allow` is not
  given `OPTIONS` twice.
* **No route is still a 404,** whatever the method: `OPTIONS /nope` is the 404 of §9.10, and `OPTIONS *` (the asterisk form, a question
  about the server and not a resource) has no route and is a 404 for an API at the root, and `not_mine()` for one that is mounted: the
  server is the application's.
* **Under `mount` (§14) it is the same under the prefix:** `OPTIONS /api/items` is the 204 with the methods of `/items`;
  `OPTIONS /items` and `OPTIONS /api` are `not_mine()`.
* **`HEAD` is not added to `Allow`**, because the layer does not answer it **[read, `src/web.cho`, `cancho/std/route.cho`,
  `cancho/packages/http-server/server.cho`: no line handles `HEAD`]**: a `HEAD` to a `GET` route is a 405 today, as any other method
  that is not declared, and it stays one. `Allow` lists what a request with that method would get an answer to.
* **Why 204 and not 200.** RFC 9110 §9.3.7 asks a successful answer to `OPTIONS` to send the header fields that describe the
  resource's options (`Allow` is its example) and defines no content for it; a 200 without content must then carry
  `Content-Length: 0`, while 204 is the status that says "success, no content" and carries no `Content-Length` (§8.6, §15.3.5).
  *The RFC is quoted from memory: this session's network did not reach `rfc-editor.org` (the proxy refused it).* The frameworks
  differ, **[read, from the packages on PyPI]**: Flask 3.1 answers its automatic `OPTIONS` with a 200 and an empty body
  (`make_default_options_response`, Werkzeug's `default_status` 200) and Django 6.1 with a 200, `Content-Length: 0` and `Allow`
  (`View.options`); Starlette 1.7 (FastAPI) has none (a method its route does not have is a 405, `routing.py`) unless its CORS
  middleware is installed, which answers a preflight with a 200 and the body `OK` (`middleware/cors.py`). A preflight is accepted with
  any 2xx (the Fetch standard's "ok status", from memory), so the status does not stand in an application's way. *Choice:* the 204,
  because it carries nothing a client could take for content and `http.respond_no_content` is the writer the standard library already
  has for exactly this answer.
* **`guard` is not reached.** The 204 is written by `dispatch`, before `guard` (§11.4), so it needs no credentials, as the 405 did not:
  what it says (the methods of a path) is what the published document says. A CORS preflight carries no credentials either.
* **CORS stays the application's** (§11.5: a policy per deployment). The layer writes no `Access-Control-*` header, on the 204 or
  anywhere. An application that serves browsers from another origin declares `OPTIONS` for the paths it opens to them and answers
  the preflight itself, with the headers of its policy (`examples/mounted` does, for `/items`); its other answers are its own, written
  with whatever headers it chooses. What it cannot do is add a header to an answer the layer writes (a 404, 405 or 422), so a browser
  hides those from a script of another origin: §16.4.
* **The document.** An implicit `OPTIONS` is not an operation and is not written: the document lists what was declared, and the 204 is
  a property of the layer, as the 404 and 405 are, which are not written either. Schemathesis (4.35.2, the version these tests ran
  with) treats `HEAD` and `OPTIONS` as methods a framework answers by itself **[read, `schemathesis/specs/openapi/checks.py`,
  `IMPLICIT_METHODS` and `allow_header_conformance`]**: it sends `OPTIONS` to each documented path in its coverage phase, skips it in
  the check that wants a 405 for an undocumented method, and checks that the `Allow` of the answer lists every documented method of
  the path and no undocumented one but `HEAD` and `OPTIONS`. An `OPTIONS` the application declares is an operation and is documented
  as one (its responses are the application's to declare: `respond_empty(heap, api, op, 204, ...)`).

### 16.3 Held to (fixed before the code)

* **Nothing else changes:** the unit tests of §9 to §15 pass with one kind of expectation changed (the 405's `Allow`, now `GET, OPTIONS`); the
  served documents of `users` and `users_pg` are the committed ones byte for byte (no `OPTIONS` is declared there); the end-to-end
  suites pass with their 405 expectations changed the same way, and Schemathesis passes against every served document.
* **Unit tests** in a test file of their own (`tests/web_test.cho` is near 2,000 lines): the 204 and its `Allow` for a path of one
  method, of several, of a parameter; no body and no `Content-Length`; `keep` honoured; the 405's `Allow` with `OPTIONS`; `OPTIONS` to no
  route a 404, to `*` a 404; an `OPTIONS` the application declared routed to it with its parameters judged (and a 422 for a bad one),
  its path's 405 listing `OPTIONS` once; mounted: the 204 under the prefix, `not_mine()` outside it and for `*`; the document of a
  declared `OPTIONS` (the key `options`) and of an API without one (no `options` key), derived by hand.
* **On a socket:** `examples/mounted` declares `OPTIONS /items` and answers it with a CORS policy (`Access-Control-Allow-Origin: *`,
  `Access-Control-Allow-Methods: GET`); `tests/mounted_e2e.py` checks the layer's 204 on `/health` and `/items/{id}` (under `/api` and at
  the root), the application's on `/items` with its headers, no `Access-Control-*` header on the layer's answers, and Schemathesis
  (which now sends `OPTIONS` and checks `Allow`).
* **Mutants** of the new code, each caught by a unit test and listed in §16.5.

### 16.4 Not in it

`HEAD` (not answered, so not listed); `OPTIONS *` answered by the layer; `Max-Forwards`; a body describing the options; a CORS policy, or a
hook to add headers to the answers the layer writes (its refusals): an application that needs `Access-Control-Allow-Origin` on a 404 or a
422 of the layer has no way to add it today, and that hook is the next step if an application asks for it.

### 16.5 As built, and what was shown

* In `src/web.cho`: `method_code` takes `OPTIONS` (5) and `method_key` writes it as `options`; `dispatch`, for a path the API has under
  other methods, builds `Allow` from `route.allowed` and adds `, OPTIONS` unless `route.find` finds a declared `OPTIONS` for the path, then
  answers an `OPTIONS` with `http.respond_no_content(204)` and any other method with the 405 as before. Nothing else changed: no new
  function, no new record.
* **Unit tests, seven, in `tests/options_test.cho`** (whole answers, head included, derived by hand):
  `test_options_to_a_declared_path_is_the_layers_204_with_allow` (one method, two, a path parameter, `Connection: close`, a query and a
  path value that would be refused, not judged; `options` in lower case a 405), `test_the_405_lists_options_and_not_head` (`HEAD` a 405,
  a declared `OPTIONS` listed once), `test_options_to_no_route_is_the_404` (`/nope`, `*`, `/`, a longer path),
  `test_an_options_the_application_declared_is_routed_to_it` (its id, its query parameter in the slot, its 422),
  `test_an_error_form_does_not_shape_the_204` (and the 405 in the form lists `OPTIONS`), `test_options_under_a_mount` (`/api/...` the
  204 and the routed `OPTIONS`; `/items`, `/api` and `*` `not_mine`) and `test_a_declared_options_is_documented_and_the_layers_is_not`
  (the document without and with a declared `OPTIONS`; `HEAD` and `options` not declarable). In `tests/web_test.cho` the three 405s
  expected `Allow: GET` and expect `Allow: GET, OPTIONS`; nothing else in its 40 tests changed. CI runs the new file.
* **On a socket:** `examples/mounted` declares `OPTIONS /items` (documented with its 204 and its `Access-Control-Allow-Origin` header)
  and answers it with `Allow`, `Access-Control-Allow-Origin: *` and `Access-Control-Allow-Methods: GET`. `tests/mounted_e2e.py`, 10 tests
  (three new): the layer's 204 on `/health`, `/items/3` and `/items/abc` with exactly `Allow` and `Connection` as headers, under `/api` and
  at the root; the application's on `/items` with its CORS headers, and `options` documented for `/items` alone; `OPTIONS /api/nope` the
  404, `OPTIONS /items`, `/api` and `*` the application's; `HEAD` a 405 with `Allow: GET, OPTIONS`. Schemathesis 509 cases, none failing.
  **Schemathesis checks the 204's `Allow`:** with `, PUT` added to it (a mutant, built into `examples/mounted`), it reports `ST205 Allow
  header mismatch ... Undocumented methods advertised: PUT` for `OPTIONS /health` and `OPTIONS /items/{id}`.
* **Nothing else changed:** `tests/e2e.py` (35 tests, Schemathesis included), the same with `USERS_PG=1` blocking and with a pool of 2
  against a throwaway PostgreSQL 16, `tests/guarded_e2e.py` (9) and `tests/formed_e2e.py` (11; Schemathesis 554 and 530 cases) pass, with
  their 405's `Allow` expectation given `OPTIONS` (`GET, POST, OPTIONS` for `/users`, `PUT, OPTIONS` for `/notes/{id}`); the served
  documents of `users` and `users_pg` are the committed ones; the six authority reports are unchanged.
* **Mutants, 10, each caught by a unit test** (a script outside the repository runs `cancho test` on both test files for each): `OPTIONS`
  not answered, any method of a known path answered with the 204, `OPTIONS` not added to `Allow`, `OPTIONS` added where it was declared
  (listed twice), `OPTIONS` not declarable, a declared `OPTIONS` documented as `delete`, the 204 keeping a connection `keep` closes, an
  error form taking the `OPTIONS` answer, the 204 without `Allow`, and `OPTIONS` matched in another case.
* **What it costs** was not measured: a 405 now makes one more `route.find`, and an `OPTIONS` is answered on the 405's path.

## 17. Cookie parameters

Status: **built** (designed first; §17.5 says what was built and shown).

### 17.1 What is asked for

OpenAPI 3.1 has four places for a parameter, `path`, `query`, `header` and `cookie` (the Parameter Object's `in`). This layer declares
the first three **[read, `src/web.cho`, `param`: `where` is 0, 1 or 2]**; a value the client keeps in a cookie (`session`, `theme`) is read
by the application by hand from the `Cookie` header, judged by nothing, and missing from the document.

### 17.2 The design

* **`cookie_param(heap, api, op, name, node, required) -> Api`**, as `header_param`: a parameter whose `where` is 3. Its slot, its
  default (`default_int`, `default_bool`, `default_text`), `slot`, `present` and the accessors are those of any parameter (§9.3, §12).
* **Where it is read.** The `Cookie` request header (its name in any case), RFC 6265 §4.2.1: `name=value` pairs separated by `;` and a
  space. Every `Cookie` field line of the request is read, in order, as one list: HTTP/1.1 clients send one (RFC 6265 §5.4), and a
  proxy that turns HTTP/2's several into one joins them with `; ` (RFC 9113 §8.2.3), which reads the same. Each piece between two `;`
  loses its leading and trailing spaces and tabs, and is split at its first `=`: the bytes before it are the name, compared with the
  declared name exactly (a cookie's name is case-sensitive), and the bytes after it the value. A value in double quotes
  (`cookie-value = DQUOTE *cookie-octet DQUOTE`, §4.1.1) is the bytes between them. *The RFC texts are from memory: the session's network
  did not reach `rfc-editor.org`.*
* **A cookie the API does not declare is ignored.** Cookies are not a closed set as an operation's query keys are (§9.10): a browser
  sends every cookie of the site's jar, whatever the operation, so `unknown` would refuse requests the client did not compose.
* **A malformed header is not refused as such.** A piece with no `=`, or an empty name, is no cookie and is skipped; the rest of the
  header is still read. The value of a declared cookie is judged as sent by its node, as a header's is (§9.10): no percent-decoding (RFC
  6265 gives a cookie's value no encoding), so a byte the cookie grammar does not allow (a space, a comma, a `\`) is the node's to
  accept or refuse. *Choice:* the same as the readers looked at **[read, from the packages on PyPI and the one installed]**: Werkzeug
  3.1 skips a piece it cannot read up to the next `;` (`sansio/http.py`, `parse_cookie`); Django 6.1 and Starlette 1.7 take a piece with
  no `=` as a cookie with an empty name (`http/cookie.py`, `requests.py`, `cookie_parser`), which no declared name is.
* **A declared cookie named twice is refused, `duplicate`**, as a query key is (§9.4). RFC 6265 §4.2.2 says a server SHOULD NOT rely on
  the order of two cookies of one name in the header (they were set with different `Path` or `Domain` attributes), and the readers
  disagree: Werkzeug keeps both and answers the first for `cookies[name]` (a `MultiDict`, its `parse_cookie` docstring), Django and
  Starlette keep the last (a `dict` written in order). Choosing one is choosing at random from the client's point of view. *Consequence,
  stated:* a browser that holds `session` for `/` and for `/api` sends both and is refused until one goes, so an API that declares a
  cookie should set it under one path. A second copy of an undeclared cookie is not looked at.
* **Refused as any parameter:** absent and required is `required`; a value its node refuses has the node's code; the pointer is
  `/cookie/<name>` (escaped as RFC 6901 says, as the others); in the operation's error form if it has one (§15), else in the
  problem document's `errors`, the same 422.
* **The document** writes it in the operation's `parameters` with `"in": "cookie"`, `required`, its description and its schema (with
  `default`), as a header.
* Records: a parameter record with `where` 3; nothing new.

### 17.3 Held to (fixed before the code)

* **Nothing changes for an operation without a cookie:** the unit tests of §9 to §16 unchanged and passing, the served documents the
  committed ones, the end-to-end suites passing, the authority reports unchanged.
* **Unit tests** in `tests/cookie_test.cho`: a required, an integer with a default and a text with a default among other cookies, with
  their slots (offsets into the request head); spaces and tabs around a piece; a quoted value; the header's name in another case; two
  `Cookie` lines; a cookie's name in another case not found; `duplicate` within one line and across two; malformed pieces (`;;`, `junk`,
  `=x`, a lone `;`) skipped; an undeclared cookie ignored, twice too; `%41` judged as three bytes; `required`, `type`, `choice`, `maximum`
  with `/cookie/...`; the refusal in an error form; and the document, derived by hand, with `"in":"cookie"` and `default`.
* **On a socket:** `examples/formed` gets `GET /notes/:id` with a required cookie `session` and an optional `theme` (`light` or `dark`,
  `light` by default); `tests/formed_e2e.py` sends them with both copies (in the form and as problem+json), and Schemathesis generates
  cookies from both documents.
* **Mutants** of the new code, each caught by a unit test and listed in §17.5.

### 17.4 Not in it

`Set-Cookie` (a response header, `response_header`); signing, sessions, expiry; Python's octal escapes inside a quoted value (Werkzeug
undoes them, this layer gives the bytes as sent); a cookie name matched in another case; `style`/`explode` of OpenAPI for a cookie that
holds an array or an object (a cookie is one scalar here, as a header is).

### 17.5 As built, and what was shown

* In `src/web.cho`: `cookie_param` (a parameter record with `where` 3), `find_cookie` and `is_cookie_header`, which `check_param` calls
  for a cookie and then judges the value as it judges a header's; `put_error` writes `/cookie/`; in `src/openapi.cho`, `put_param` writes
  `"in":"cookie"`. Nothing else: defaults, slots, the error form and the 422 are the parameters' own.
* **Unit tests, four, in `tests/cookie_test.cho`:** `test_a_cookie_is_read_from_the_cookie_header_into_its_slot` (14 requests: the
  slots and offsets, spaces and tabs, the header's name in another case, a quoted value, a lone quote, `a=b`, two `Cookie` lines,
  pieces that are no cookie, undeclared cookies twice and names that contain the declared one, `%41` as sent, a cookie beside a header,
  a cookie not taken as a query key), `test_a_cookie_is_refused_by_rule_at_its_pointer` (`required`, a piece `session` with no `=`, a name
  in another case or with a space before `=`, `duplicate` in one line and across two, `min_length` of `""`, `max_length`, `type` for `x`
  and `%35`, `maximum`, `choice`, three at once, a name escaped in its pointer), `test_a_cookie_is_refused_in_the_form_of_its_operation`
  and `test_a_cookie_is_documented_in_cookie` (derived by hand: `"in":"cookie"`, `required`, an integer and a text `default`). The 51 tests
  of the other two files pass unchanged. CI runs the new file.
* **On a socket:** `examples/formed` has `GET /notes/:id` with the cookies `session` (required, 1..64) and `theme` (`light` or `dark`,
  `light` by default), answering `{"id":..,"theme":..}`. `tests/formed_e2e.py`, 15 tests (three new): three cookie headers that reach the
  handler, both copies; five that are refused (absent, twice, `Session`, `theme=blue`, `session=""`), in the form and as problem+json;
  the two parameters documented in `cookie`. Schemathesis 628 and 648 cases in the suite's run, and 3,648 in one run of 500 examples by
  hand, none failing. **Schemathesis sends the cookies:** with them documented `in: header` (a mutant built into `examples/formed`), it
  reports `ST202 Schema-valid request rejected`.
* **Nothing else changed:** `tests/e2e.py` three ways (35 tests each; a throwaway PostgreSQL 16), `pgen`'s output, `tests/guarded_e2e.py`
  (9), `tests/mounted_e2e.py` (10; 515 cases) pass; the six authority reports are unchanged. The one expectation that moved is the 405 of
  `PUT`-only `/notes/{id}` in `tests/formed_e2e.py`, whose path now has `GET` too (`Allow: PUT, GET, OPTIONS`).
* **Mutants, 18, each caught by a unit test:** a cookie declared as a header, the `Cookie` header's name compared in its case, only the
  first `Cookie` line read, the duplicate not refused, the last of two taken, leading blanks kept, trailing blanks kept, a tab not a blank,
  quotes kept, a lone quote stripped, a split at the last `=`, a piece without `=` taken as a name, a name compared as a prefix, the piece
  after a `;` skipped, a cookie's value percent-decoded, its pointer under `/header/`, a cookie documented in `header`, the duplicate not
  passed on to the judging. One survived the first run (a piece without `=` taken as a name: its value would have been a slice that ends
  before it starts), for want of a test of a bare `session`; it has two now and is caught.
* **What it costs** was not measured: an operation without a cookie is unchanged; one with `k` cookies reads the `Cookie` lines `k`
  times, each a pass over their bytes.

## 18. Header lines on every answer the layer writes

Status: **built** (designed first; §18.5 says what was built and shown).

### 18.1 What is asked for

An application that sends the same header lines on every answer (`X-Content-Type-Options: nosniff`, `Cache-Control: no-store`,
`Referrer-Policy: no-referrer`) writes them on its own answers with `server.reply_with`'s `extra`. The answers the layer writes itself
cannot carry them **[read, `src/web.cho`, `src/refusals.cho`]**: `dispatch`'s 404, 405, 204 (§16) and 422, `guard`'s 401 and 403, and
`check_body`'s 400, 415 and 422 are written with only the layer's own lines (`Allow`, `WWW-Authenticate`), into `out`, and returned as
bytes; the application could only take the head apart after the fact to add a line.

### 18.2 The design

* **`always_headers(heap, api, lines) -> Api`** declares, once, at start-up, header lines written on every answer the layer writes:
  `lines` is `Name: value` lines separated by CRLF, the last one's CRLF optional (`"X-Content-Type-Options: nosniff\r\nCache-Control:
  no-store"`), as `http.respond_head_with`'s `extra` takes them. A later call replaces an earlier one; `""` declares none again (as
  `mount` does, §14). **`always_headers_of(api)`** reads back what took (empty for none), so that the application can put the same lines
  on its own answers (`server.reply_with(heap, out, 200, body, keep, web.always_headers_of(api))`) from one declaration.
* **Where they are written:** on every answer the layer writes itself, after its own lines: `dispatch`'s 404, 405, 204 and 422,
  `guard`'s 401 and 403, `check_body`'s 400, 415 and 422, in an error form (§15) or as problem+json alike. **Not** on the answers the
  application writes (its handler's, its own 404 for `not_mine()`), nor by the writers the application calls with no `Api` in hand
  (`unauthorized`, `forbidden`, `stream_head`): those take no `Api`, so they cannot read the declaration, and giving them one would
  change their signature for every caller. *Choice:* the application's answers are the application's, written with the `extra` it
  chooses; `always_headers_of` is how they get the same lines without a second copy of them. (A layer that wrote into the application's
  answers would be a callback around them, which §2 rules out.)
* **What is refused, at declaration, with a rule tag.** `always_headers_take(lines)` answers 0, or the code of what is wrong, and
  `always_headers_rule(code)` the tag of that code; `always_headers` traps on a code that is not 0, at start-up, as `error_form` does on a
  template it does not take (§15: the program's mistake, found when the API is declared, and asked first by an application that reads its
  lines from its configuration):
  * **`web.headers.syntax` (1):** not lines `http.valid_extra` takes (a line with no `:`, a name that is not a token, a bare CR or LF, a
    blank line, a NUL);
  * **`web.headers.reserved` (2):** a name the layer writes itself, in any case: `Content-Type`, `Content-Length`, `Connection` and
    `Transfer-Encoding` (the head writers' own: two `Content-Length`s are a malformed response, RFC 9112 §6.3), `Allow` (the 405's and the
    204's) and `WWW-Authenticate` (the 401's and 403's). Each is a fact of the answer it is on, which a line declared for every answer
    would contradict;
  * **`web.headers.duplicate` (3):** one name twice, in any case. HTTP allows a field line to be repeated where its value is a list,
    and that is the same as one line with the values joined by commas (RFC 9110 §5.3); the exception, `Set-Cookie`, has no place on a
    refusal. *Choice:* one line per name, so that a name given twice is read as the mistake it most likely is. *The RFCs are cited from
    memory, as in §16 and §17: the session's network did not reach `rfc-editor.org`.*
* **The document does not describe them.** OpenAPI describes headers per response (`headers` of a Response Object); a line on every
  answer would be written into every response the document declares, the layer's refusals and the shared problem response included, for
  no reader that needs it (Schemathesis does not check a header the document does not declare). *Choice:* not written.
* **Records:** `17, text_off, text_len, 0, 0, 0, 0, 0`; the latest is the declaration (an empty text is none). The writers of the
  layer's answers read it with one scan of the records, as `form_of` does, only when they write an answer.

### 18.3 Held to (fixed before the code)

* **Nothing changes without a declaration:** every unit test of §9 to §17 unchanged and passing, the end-to-end suites passing, the
  served documents and authority reports unchanged.
* **Unit tests** in `tests/always_test.cho`: each answer of the layer, whole, with the lines after its own (`dispatch`'s 404, 405 plain
  and in a form, 204, 422 plain and in a form; `guard`'s 401 both ways and 403; `check_body`'s 415, 400 and 422 plain and in a form);
  a route found leaves `out` empty; `unauthorized` and `forbidden` unchanged; a later declaration replaces, `""` clears, and
  `always_headers_of` reads back; what `always_headers_take` takes and refuses, with each code and its tag.
* **On a socket:** `examples/guarded` declares the three lines above and puts them on its own answers with `always_headers_of`;
  `tests/guarded_e2e.py` checks that every answer it sees (200, 202, 401, 403, 404, 405, 204) carries each of them once.
* **Mutants** of the new code, each caught by a unit test and listed in §18.5.

### 18.4 Not in it

Lines per operation (one set for the API); lines that depend on the request (a request id, an `Access-Control-Allow-Origin` that
echoes the `Origin`); the writers without an `Api` (above); describing the lines in the document; the 413 and the other answers
`http.server` writes before the application sees a request.

### 18.5 As built, and what was shown

* In `src/refusals.cho` (542 lines): `always_headers`, `always_headers_of`, `always_headers_take`, `always_headers_rule` and `with_always`,
  which joins the layer's own lines and the API's; `answer_refusal` (the 404, 401, 403, 400, 415 and the 405 in a form), `answer_listed`
  (a 422 in a form) and `check_body`'s plain 422 write through it. In `src/web.cho` (1,879 lines): `dispatch`'s 204 and plain 405, and
  `answer_parameters` (the plain 422 of a parameter), which takes the lines as an `extra` now. Every `extra` the layer passes is empty or
  ends in CRLF, so the two are joined as they are; the 405 in a form passes its `Allow` alone to `answer_refusal`, which adds the API's
  lines once. `scripts/publish.sh` republished the store.
* **Unit tests, four, in `tests/always_test.cho`:** `test_every_answer_of_the_layer_carries_the_lines_after_its_own` (the 404, the 405,
  the 422 of a parameter, the 204, the 401 both ways, the 403, the 415, the 400 and the 422 of a body, each whole; a route found, plain and
  with a body, leaves `out` empty; `unauthorized` unchanged), `test_every_refusal_in_a_form_carries_the_lines` (the 405, both 422s and
  the 401 in a form), `test_a_later_declaration_replaces_and_an_empty_one_clears` (lines that end in CRLF too) and
  `test_what_always_headers_takes_and_refuses_by_rule` (7 taken, among them names that contain a reserved one; 7 refused by syntax, 7 as
  reserved in any case, 3 duplicates in any case and in any position; each tag). The 51 tests of the other three files pass unchanged; CI
  runs the new file.
* **On a socket:** `examples/guarded` declares `X-Content-Type-Options: nosniff`, `Cache-Control: no-store` and `Referrer-Policy:
  no-referrer` and passes `always_headers_of` to its own `server.reply_with`. `tests/guarded_e2e.py` (10 tests, one new) checks every
  answer it receives for each line exactly once, and one answer of each status: 200, 202, 401, 403, 404, 405 and 204. With the lines
  dropped from `with_always` (a mutant), the suite fails on the 401, 403 and 404. The served document and `docs/authority-guarded.json`
  are unchanged.
* **Nothing else changed:** `tests/e2e.py` three ways (35 tests each; a throwaway PostgreSQL 16), `pgen`'s output, `tests/mounted_e2e.py`
  (10; Schemathesis 540 cases) and `tests/formed_e2e.py` (14; 620 and 625) pass, and the six authority reports are unchanged.
* **Mutants, 26, each caught by a unit test:** the lines left off a refusal, a refusal in a form, a 422 in a form, a body's plain 422, the
  204, the plain 405 and a parameter's plain 422; the lines twice on the 405 in a form; the lines written before the layer's own; the
  layer's own lines dropped; the first declaration read instead of the latest; reserved names not refused, and each of the six names
  alone; duplicates not refused; names compared in their case; a prefix taken as the same name; only the first line compared for
  duplicates; only the first line checked; syntax not checked; two tags swapped. **A 27th, a refused declaration taken (no trap), is not
  caught by a unit test:** a trap ends `cancho test`, so the trap is shown by hand. A copy of `examples/guarded` that declares `Allow:
  GET` exits with status 132 (SIGILL) at start-up, and with the mutant it starts and listens. The decision itself
  (`always_headers_take`) is unit-tested. The first build added a CRLF between the layer's lines and the API's when the layer's lacked
  one; the mutant that left it out survived, because no `extra` the layer passes lacks one, and the branch was removed.
* **What it costs** was not measured: an answer the layer writes scans the records once more for the lines and copies them; a request
  that goes through is unchanged.

## 19. A path parameter that is part of a segment

Status: **built** (designed first; §19.5 says what was built and shown), on the compiler CI pins (cancho `dee12353`, §19.6).

### 19.1 What is asked for

Two path shapes that OpenAPI 3.1 writes and this layer could not declare: the custom-method style, `POST /tasks/{id}:cancel` (a verb
on one resource, after a `:`), and a parameter with a suffix or a prefix, `GET /files/{name}.json`, `GET /v{n}/items`. A template's
parameter there is part of a segment, not the whole of it.

### 19.2 What there was **[read]**

* **The layer does not match paths itself** (`src/web.cho`): `operation` hands the pattern to `std.route.add`, `find` is `route.find`,
  `dispatch` reads the parameters from `route.find`'s table, and the 405's and the 204's `Allow` come from `route.allowed` (§16). Mounting
  (§14) strips the prefix and routes the rest the same way.
* **`std.route` at the compiler pinned before this section** (cancho `cb0d734b`, `std/route.cho`, `docs/http.md` §5) has `:name`, a whole non-empty segment,
  and `*name`, the rest. The `:` that starts a parameter cannot also end one, so `/tasks/:id:cancel` is one parameter named `id:cancel`.
  Of the parameterised routes that fit, the one added first wins; a path is matched as sent (`%3A` is not `:`), and a parameter is a raw
  range that `dispatch` decodes before its node judges it (§9).
* **At declaration** `route.add` traps on a malformed pattern and on a second static route with the same method and path; two
  parameterised patterns that fit the same paths (`/a/:x` and `/a/:y`) are both taken, the second never reached. The document turned
  every `:` and `*` into `{` wherever it stood, and grouped operations into one path by the pattern's text.
* **So the layer needed the router to change.** Matching here would be a second router beside `std.route`, and the 405, the 204 and
  `dispatch`'s parameter table would have to follow it. *Choice:* the change is in `std.route` (cancho, `docs/http.md` §5.2, commit
  `dee12353`), and this layer declares, checks and documents.

### 19.3 The design

* **A template** is `std.route`'s pattern: a segment is a literal, `:name`, `*name` (last only), or `prefix{name}suffix` with either
  part possibly empty (`{id}` alone is `:id`). **One parameter a segment**: `{a}-{b}` could split `x-y-z` two ways, and no rule here would
  pick one, so it is refused (below).
* **Matching** (`std.route` §5.2): a segment fits `prefix{name}suffix` when it starts with the prefix, ends with the suffix and has at
  least one byte between them; that is the value, which never holds a `/`.
* **Precedence** (`std.route` rule 2): **the most specific template that fits a path claims it, under every method, whatever the order
  the operations were declared in.** Templates are compared segment by segment from the left, and the first segment whose kinds differ
  decides: a literal, then literal text beside a parameter, then a bare parameter, then a rest. With `GET /tasks/{id}` and `POST
  /tasks/{id}:cancel`, `POST /tasks/7:cancel` is the cancel operation and `GET /tasks/7:cancel` a 405 whose `Allow` is `POST, OPTIONS`
  (an `OPTIONS` the same in a 204); with `GET|PUT /lists/{list}/items/{item}` declared before `GET /lists/{list}/items/latest`, `GET
  /lists/a/items/latest` is the second, and `PUT` there a 405 whose `Allow` is `GET, OPTIONS`; a static template the same (`POST
  /items/latest` beside `GET /items/{id}`). `/tasks/{id}` alone, with nothing to claim the path from it, takes `7:cancel` as its `id`,
  which its node then judges (an integer node refuses it: `type`). *Why a claim:* the document writes each template as its own path, so
  a method it lacks is that path's 405, and `Allow` lists the methods of the template the path matches. Two findings led here. A first
  version only preferred the narrow route among those with the request's method: `GET /items/2:archive` went to `GET /items/{id}`, and
  `OPTIONS` answered `Allow: GET, POST, OPTIONS`, which Schemathesis refused from the document (ST205, "undocumented methods
  advertised: GET"). A second claimed the path only for literal text beside a parameter and left every other overlap to the order of
  declaration: with `GET|POST /shelves/{s}/books/{isbn}` declared before `GET /shelves/{s}/books/recent`, `GET
  /shelves/x/books/recent` reached the first with `isbn` `recent` (a 422) and the 405 there said `Allow: GET, POST` (ST205 again). An OpenAPI
  document gives its operations no order, so a layer that is its document cannot rest a rule on one. *Read:* OpenAPI 3.1 matches
  concrete paths before templated ones; it says nothing about two templated ones, which `std.route` decides as above.
* **Encoding** is `std.route`'s: the prefix and suffix are matched as sent, so `/tasks/7%3Acancel` is not the cancel operation; it is
  `/tasks/{id}`, whose value is judged decoded (`7:cancel`), as every path value is (§9).
* **Refused at declaration, each with a rule tag.** `template_takes(api, method, template)` answers 0 or a code, `template_rule(code)`
  its tag, and `operation` and `internal` trap on a code that is not 0, at start-up, as `always_headers` does (§18):
  * **`web.template.shape` (1):** no leading `/`, a `/` at the end, an empty segment, a `*name` that is not last (what `route.add`
    traps on);
  * **`web.template.empty_name` (2):** `{}`, `:` or `*` with no name;
  * **`web.template.unbalanced` (3):** a `{` without its `}`, a `}` without its `{`, a brace inside a brace, or a brace in a `:name` or
    `*name` (the document would write `{a{b}}`);
  * **`web.template.two_params` (4):** two parameters in one segment;
  * **`web.template.same_paths` (5):** an operation of the same method whose template fits exactly the same paths: the same segments,
    literals equal, parameters with the same prefix and suffix whatever their names (`:id`, `{id}` and `{key}` are one), a rest with a
    rest. The second could never be reached. Narrower or overlapping templates (`/tasks/{id}` and `/tasks/{id}:cancel`, `/f/{x}.json`
    and `/f/a{x}`) are other paths, which rule 2 orders;
  * **`web.template.renamed` (6):** an operation of another method whose template fits exactly the same paths with its parameters
    named otherwise (`GET /tasks/{id}`, `DELETE /tasks/{key}`): OpenAPI 3.1 calls two such paths identical, and the document would have
    both.
  A method the layer does not route is not refused here: `operation` answers -1 for it, as before.
* **The document writes the template as declared**, `:name` and `*name` as `{name}` and nothing else changed: `/tasks/{id}:cancel` is
  an OpenAPI 3.1 path template. Operations whose templates fit the same paths are one path (`GET /items/:id` and `DELETE /items/{id}`
  are both under `/items/{id}`), which `renamed` makes the same thing as one written path.
* **Mounting** is unchanged: the template is matched against the rest of the path after the prefix, and a text value is still its start
  and end in the request.

### 19.4 Held to (fixed before the code)

* **Unit tests** in `tests/template_test.cho`: what `template_takes` takes and refuses, each code with its tag; the same paths refused
  under one method and the renamed under another, overlapping ones taken; a parameter beside literal text routed and judged, the claim,
  the 405 and the 204 under it, an escaped suffix, an empty value, a `/` in a value, a prefix in a first segment; the bare route alone
  taking `7:cancel`; a literal segment declared after a parameter one, and a static template after a parameterised one, winning the path
  with its 405 and its `Allow`; the same under a mount; the document. Every unit test of §9 to §18 unchanged and passing.
* **On a socket:** `examples/mounted` declares `POST /items/{id}:archive` and `POST /items/latest` after `GET /items/{id}`;
  `tests/mounted_e2e.py` checks them under `/api` and at the root, and Schemathesis generates requests for them from the document.
* **Mutants** of the new code, each caught by a unit test, listed in §19.5.

### 19.5 As built, and what was shown

* **In `src/templates.cho`** (a fourth file of the module, `scripts/publish.sh` joins it): `template_takes`, `template_rule`, the segment
  reader they share, `tpl_same_paths` and `tpl_same_names`, and `capture_index`, moved from `src/web.cho` and taught `{name}`. In
  `src/web.cho` (1,862 lines): `declare` asks `template_takes` and traps. In `src/openapi.cho`: `put_path_key` turns a `:` or `*` into
  `{` only where a segment starts, and `same_path` is `tpl_same_paths`. `scripts/publish.sh` republished the store.
* **Unit tests, seven, in `tests/template_test.cho`:** `test_what_a_template_may_be_and_each_refusal_by_rule` (10 taken, 5 shapes, 4 empty
  names, 8 unbalanced, 2 with two parameters; each tag, and none for 0 and 7), `test_two_templates_that_fit_the_same_paths_are_refused`
  (6 same paths, 3 renamed, 2 the same paths named alike under another method and 11 other paths taken, `HEAD` -1), `test_a_parameter_beside_literal_text_is_routed_and_judged`,
  `test_a_bare_parameter_alone_takes_the_whole_segment`, `test_a_literal_segment_wins_over_a_parameter_whatever_the_order` (the
  two-level shape above with other names, and a static template; it fails with the compiler of the narrow-only rule),
  `test_a_parameter_beside_literal_text_under_a_mount` and
  `test_the_document_writes_the_template_as_declared`. The 56 tests of the other four files pass unchanged; CI runs the new file.
* **On a socket:** `tests/mounted_e2e.py`, 12 tests (two new), under `/api` and at the root: `POST /items/2:archive` 200 (and
  `%32:archive`), `7:archive` 404, `0:archive` and `x:archive` 422; `GET /items/2:archive` 405 with `Allow: POST, OPTIONS`, and `OPTIONS`
  a 204 with the same; `GET /items/2:other` and `GET /items/2%3Aarchive` 422 (`/path/id`, `type`); `POST /items/2%3Aarchive`,
  `/items/:archive` and `/items/2:archived` 405 (they are `getItem`'s path), `/items/a/b:archive` 404; the document has
  `/items/{id}:archive` with its `id` parameter and is valid OpenAPI 3.1. `POST /items/latest` 200, `GET /items/latest` 405 with `Allow:
  POST, OPTIONS` (not `getItem` refusing `latest`), `OPTIONS` a 204 with the same, `GET /items/3` still 200 and `POST /items/3` 405.
  **Schemathesis handles both:** it loads the document, generates `POST /api/items/2:archive`, `OPTIONS /api/items/2:archive` and the
  same for `/api/items/latest`, and passes (543 cases in each of two runs, and 564 on `dee12353`; 6 operations). It is also what found that the first rule was
  wrong (§19.3), and with the compiler of the narrow-only rule it fails again on `/items/latest` (ST205, `Allow: GET, POST, OPTIONS`,
  "undocumented methods advertised: GET"; 554 cases, 1 failure), as does the new e2e test. `docs/authority-mounted.json` is unchanged.
* **Nothing else changed** (with the compiler of §19.6): `tests/e2e.py` three ways (35 tests each; a throwaway PostgreSQL 16), `pgen`'s
  output, `tests/guarded_e2e.py` (10) and `tests/formed_e2e.py` (15; Schemathesis 688 and 622) pass, the six authority reports are
  unchanged, the store is what `src/*.cho` publishes, `benches/check.sh` agrees, and the site's checks pass.
* **Mutants, 26, each caught by a unit test** (a script outside the repository, which counts a mutant caught when `cancho test` exits
  non-zero): two parameters read as unbalanced; a second `{`, a `}` with no `{`, two `}`, a brace in a `:name`, an unclosed `{` taken;
  an empty `:name` and `{}` taken; an empty segment, a rest not last and no leading `/` taken; the same paths not refused, or refused
  whatever the method; the renamed not refused; names compared only in the first segment; prefixes or suffixes not compared; a rest the
  same as a parameter; literals compared as equal; a longer template the same; the root the same as anything; a tag swapped; only a rest
  found as a capture; a capture's name taken with its braces; a `:` written as `{` in the middle of a segment; `same_path` by text. **A
  27th, a refused template taken (no trap in `declare`), is not caught by a unit test:** a trap ends `cancho test`, so it is shown by
  hand: a copy of `examples/mounted` that declares `GET /items/:key` after `GET /items/{id}` exits with status 132 (SIGILL) at start-up,
  and with the mutant it starts and listens (`std.route` takes the second pattern and never reaches it). A first version told a whole
  `{id}` from `pre{id}suf` (two kinds); the mutants that merged them, or skipped the second when looking for a capture, survived, because
  nothing here reads the difference, and the branch was removed.
* **What it costs** was not measured: a declaration compares its template with every operation's (start-up work); a request pays what
  `std.route` pays for its rule 2 (`docs/http.md` §5.2: a second pass over the candidates, and a comparison of templates).
* **Mutants of the precedence** are `std.route`'s, not this layer's (it has no code for it): 19, each caught by `tests/lex/route_test.cho`
  (`docs/http.md` §5.2).

### 19.6 The compiler it needs

`std.route`'s `{name}` and rule 2 are in cancho `dee12353` (main), which `CANCHO_REV` in `.github/workflows/ci.yml` pins. With the
compiler pinned before (`cb0d734b`) `operation` traps on any template with a brace, `examples/mounted` does not start, and
`tests/template_test.cho` and `tests/mounted_e2e.py` fail. Everything in §19.5 was run with a compiler built from `dee12353` by
`scripts/build-standalone.sh` (stage 2 equal to stage 3), and `CANCHO_DIR` a checkout of that commit.

## 20. A page that shows the document

Status: **built** (designed first; §20.6 says what was built and shown), on the compiler CI pins (cancho `dee12353`).

### 20.1 What is asked for

FastAPI serves its OpenAPI document and also a page at `/docs` that shows it to a person: every operation, its parameters, its body
and its answers, with a form to send a request. This layer writes the document (`web.openapi`) and has no page. A person reads the
JSON, or loads it into a viewer.

### 20.2 What there is **[read]**

* **FastAPI's page** is Swagger UI: an HTML page that loads about 1.4 MB of third-party JavaScript and CSS (Apache-2.0), from a CDN by
  default, and points it at the document. Redoc is the same idea (MIT, about 1 MB, no form to send a request).
* **Here,** a service is one binary, and what it may touch is reported by `cancho authority` and pinned (§4). Serving a viewer's files
  from disk would add `fs_read` to every service's report; embedding them would add a megabyte or more to every binary, and a pinned
  third-party program to keep up to date. A CDN would be a page that loads code from a server the service does not run.
* **The document is already the whole contract** (§8), and `std.json` reads it without allocating a tree: a tape of three ints a node,
  each pointing into the source (`std/json.cho`; a number or a string node holds its byte range in the source).

### 20.3 The design

* **`web.docs_page(heap, doc, doc_url) -> buffer.Buffer`**: one self-contained HTML page written from an OpenAPI document as text, the
  one `web.openapi` wrote. It is written from the document, not from the declaration, so the page shows exactly what the document
  says and the reading of the declaration is not written a second time. `doc_url` is the link to the document as the page should write
  it (`openapi.json` for a page served beside it).
* **What the page holds,** in the document's order:
  * the title and version (`info`), and a link to the document;
  * every operation, each a `<details>` element closed by default, its `<summary>` the method, the path and the `operationId` (and
    `summary`, when there is one); inside: `description`, `security`, the parameters (the path's and the operation's) with where each
    is, whether it is required, and its schema; the request body's media types and schemas; each response's status, description,
    media types and schemas;
  * the components (`components.schemas` and `components.responses`), each with an anchor.
* **A schema is shown as its JSON text,** indented, with each `$ref` to `#/components/schemas/X` or `#/components/responses/X` a link to
  that component's anchor. A string is shown as it is written in the document (its escapes kept), a number as its text.
* **A form to send a request,** in each operation: a field for each path, query and header parameter, a text area for a JSON body when
  there is one, and a button. A short script in the page (written here, no third-party code) builds the URL from `servers[0].url`, or
  from the page's own origin when there is no `servers`, sends the request with `fetch` on the page's origin, and shows the status,
  the headers and the body. A field at the top takes a bearer token, held in the page only (never stored), and sent as
  `Authorization: Bearer ...` when it is not empty. Cookie parameters get no field: a page's script cannot set a `Cookie` header.
* **Everything from the document is escaped** for HTML (`&`, `<`, `>`, `"`, `'`), in text and in attributes. The script reads what it
  needs from `data-` attributes of the form, never from text written into the script, so a name in the document cannot become code.
  An anchor's `id` is the component's name escaped for HTML; a link's `href` is the same name percent-encoded.
* **No input reaches a panic.** A document that is not JSON, or JSON that is not an object, is a page that says so (`<p>` with the
  parser's message), and a member of the wrong kind (`paths` an array, a parameter a string) is skipped as if it were not there.
* **Served by the application,** like the document: it declares the route with `internal` (served, not documented) and answers the bytes
  with `text/html; charset=utf-8`. The page is written once, at start-up, from the document.
* **Nothing new in what a service may touch:** `docs_page` is pure (`[heap]` only), and the page asks the browser to load nothing from
  anywhere (no external script, style, font or image).

### 20.4 Held to (fixed before the code)

* **Unit tests** in `tests/docs_test.cho`: an operation's whole `<details>` block for a small document, derived by hand and compared byte
  for byte; escaping of each of the five characters in text and in an attribute; a `$ref` as a link and a percent-encoded `href`; path
  parameters and operation parameters both shown, a cookie parameter given no field; a body's text area only for an operation with a
  body; `servers` read for the base; a document that is not JSON, that is not an object, and members of the wrong kinds, each a page and
  no trap; the page has no `src=` or `href=` that leaves it (only `#...` and `doc_url`).
* **On a socket:** `examples/mounted` serves `/docs` beside `/openapi.json` (under `/api` and at the root); `tests/mounted_e2e.py` checks
  the status, the media type, that every operation of the document is on the page, that the link to the document resolves, and that the
  page's tags balance. The document is unchanged (an `internal` route is not in it), so Schemathesis runs as before.
* **In a browser,** by hand: the page of the mounted example opened, an operation sent from its form, and the answer shown.
* **Mutants** of the new code, each caught by a unit test, listed in §20.5.

### 20.5 Not in it

* No `$ref` other than to `#/components/schemas/...` and `#/components/responses/...` is a link (the layer writes no other).
* No validation of a body in the page: the server judges it, and its refusal is what the form shows.
* A service whose `Content-Security-Policy` forbids inline script (`always_headers`, §18) gets a page that reads but cannot send; the page
  says nothing about it. Moving the script to a second route is open.

### 20.6 As built, and what was shown

* **In `src/docs_page.cho`** (a fifth file of the module, 626 lines; `scripts/publish.sh` joins it and the store was republished):
  `docs_page` and its private helpers, each named `dp_...` (the module is one scope, and `openapi.cho` already has a `put_operation`).
  The style and the script are written a line at a time: a cancho string literal does not span lines. A response that is a `$ref` is
  shown as the component's name, linked; a `$ref` inside a schema as its JSON text, linked. `examples/mounted` declares `GET /docs` with
  `internal` after `/openapi.json` and writes the page once in `setup`. `src/web.cho` is unchanged (1,862 lines).
* **Unit tests, seven, in `tests/docs_test.cho`:** `test_an_operation_is_its_block_derived_by_hand` (`getItem`'s whole block, written
  out from §20.3 before the code ran, equal byte for byte; the `POST`'s path-level field and body; the components and the header),
  `test_everything_from_the_document_is_escaped`, `test_a_reference_is_a_link_to_its_component_percent_encoded`,
  `test_the_base_is_a_path_on_this_origin_or_nothing` (seven bases), `test_the_page_loads_nothing_and_links_only_to_itself_and_the_document`,
  `test_a_document_that_is_not_what_the_layer_writes_is_a_page` (not JSON, empty, an array, a string, and members of every wrong kind:
  a page each and no trap) and `test_a_schema_is_its_json_text_and_the_link_to_the_document_escaped`. The 63 tests of the other five
  files pass unchanged; CI runs the new file.
* **On a socket:** `tests/mounted_e2e.py`, 14 tests (two new): `GET /api/docs` and `GET /docs` at the root are 200
  `text/html; charset=utf-8`; the page's tags balance (an `html.parser` that pops each closing tag), nothing on it loads anything (no
  `src`, no `<link>`); its `op-` ids are the document's six `operationId`s and its `schema-` ids the document's schemas; every `#`
  link names an id on the page, and the one other link resolves from `/api/docs` to `/api/openapi.json`, which is the document;
  `data-base` is `/api` under the prefix and empty at the root; `/docs` is not in the document, `GET /docs` outside the prefix is the
  application's 404 and `POST /api/docs` a 405. Schemathesis runs on the unchanged document and passes.
* **In a browser** (the mounted example under `/api`): the page shows the six operations; `getItem` opened, `id` 2 typed and sent, and
  the form showed `200 OK`, its headers and `{"id":2,"name":"two"}`. The page made two requests, itself and that one, and logged
  nothing to the console.
* **Mutants, 38, each caught by a unit test** (a script outside the repository: one at a time, baseline first, the source restored and
  compared after each): each of the five escapes dropped; a space or a `/` left unencoded, a wrong hex letter or nibble; each anchor
  misnamed; an empty component name linked; a response's link as JSON text, a schema's `$ref` not linked; the base taking `//`, an
  escaped string or any text; a cookie given a field, `required` dropped or swapped, the path-level rows or fields dropped, a text area
  for every operation; any key taken as a method, an operation that is not an object taken, a document that is not an object taken;
  indentation, commas and numbers; a string decoded in a schema; an empty group of components headed, a heading with no components;
  a response `$ref` ignored; the title, the summary, the capital method; the link to the document and an operation id unescaped.
  **Four survived the first tests** (commas, numbers, an empty group, the document's link unescaped): no test had a schema with two
  members or a number, an empty group, or a `doc_url` to escape. The seventh test was written for them.
* **Nothing else changed:** `tests/e2e.py` three ways (35 tests each; a throwaway PostgreSQL 16), `tests/guarded_e2e.py` (10) and
  `tests/formed_e2e.py` (15) pass, the six authority reports are unchanged (the page adds nothing a service may touch), the store is
  what `src/*.cho` publishes, `cancho fmt --check` passes, and the site's checks pass.
* **Not run here:** `benches/check.sh` (its C server includes `sys/epoll.h`, which macOS does not have; CI runs it on Linux), and a page
  for a large document: its size and the time to write it were not measured.


## 21. Writing the document in time that grows with the declaration

Status: **built** (designed first; §21.5 says what was built and shown), on the compiler CI pins (cancho `dee12353`).

### 21.1 What is asked for

A service with 179 operations (`cancho-ota`) writes its document and its page twice at start-up, once for each place the API is served.
That is 38 ms of its 45 ms start-up, and it grows with the square of the API: `docs/benchmarks.md` ("Does the size of the API
matter?") recorded the writer as "still quadratic" in 2026-10. Each operation added to a real service now costs more start-up than the
one before it, and the service's own rule stops a step that makes its checks 10% slower.

### 21.2 What there is **[read]**

* **`web.openapi`** (`src/openapi.cho`) reads the records of the declaration (§8: 8 ints each, in the order declared). For every
  operation it scans *all* the records again: for its query parameters, its body, its answers, its summary and description
  (`words_of`), each parameter's description (`note_of`) and its error form (`form_of`, `item_of` in `src/refusals.cho`). Writing a
  schema scans them for the component it may be (`comp_of`). `put_paths` asks, for each operation, whether an earlier one has the same
  path (a scan of the earlier records, each a `tpl_same_paths`), and for each path scans all the records for its path parameters, each
  then checked against all the earlier ones (`path_param_seen`).
* **Measured** (a program that declares `n` operations shaped like a real API's: two to a path, a path parameter, a query parameter or
  a body, a summary, a parameter's description, a 200 and two problems, a bearer requirement): one document takes 0.3 ms at 50
  operations, 4.7 ms at 200, 18.6 ms at 400 and 73 ms at 800. Four times the time for twice the operations. The page written from it
  (§20) is 0.4 ms at 200 and is not where the time goes.
* **`std.map`** is a hash map from bytes to a value; `web` does not import it yet.

### 21.3 The design

* **An index of the declaration, built once at the start of `openapi`, in one pass over the records, and dropped at its end.** It holds:
  * for each operation, a chain of its own records (its parameters, body, answers, words, notes, form and item), in the order they were
    declared: each scan "every record whose operation is `op`" becomes a walk of that chain, which visits the same records in the same
    order;
  * for each operation, the path it belongs to: one number per distinct path, found through a `std.map` whose key is the path's
    *shape* (each segment a literal's text, a parameter's prefix and suffix with its name left out, or a rest), so two templates with
    the same key are exactly those `tpl_same_paths` calls the same;
  * for each path, its operations and its path parameters, each a chain in declaration order;
  * for each schema node, the component it is (the first declared, as `comp_of` answers), or -1.
* **The document is byte for byte what it was.** Every choice that depended on order (the first operation of a path writes it, the last
  declared summary wins, the first own form wins over the default) is made on the same records in the same order.
* **Nothing else changes:** the records, `dispatch`, `guard`, `docs_page` and every public function's signature. The index is private
  to `src/openapi.cho`.

### 21.4 Held to (fixed before the code)

* **The same bytes:** the document of every example and every test is unchanged, and the document of the benchmark program at 0, 1,
  50, 200 and 800 operations is equal byte for byte before and after. `cancho-ota`'s 179-operation document and page are equal byte
  for byte before and after.
* **Linear, measured:** twice the operations is at most a little over twice the time (no factor of four), from 200 to 800 operations.
* The unit tests, the end-to-end tests and the authority reports pass unchanged; the store is what `src/*.cho` publishes.

### 21.5 As built, and what was shown

* **In `src/openapi.cho`** (959 lines; `src/web.cho` 1,863, one line more for `import std.map;`): the index is one `box_slice` of ints,
  `ix_build` fills it in three passes over the records (each operation's records; each operation's path, numbered through a `std.map`
  keyed by `ix_shape`; each path's path parameters), and `openapi` drops it once the paths are written. `same_path` and `comp_of` are
  gone; `note_of`, `words_of`, `path_param_seen`, `put_operation` and `put_paths` walk chains; the refusal schemas read the form and
  item through `ix_own_or_default`. `dispatch`, `guard` and the records are untouched, and the store was republished.
* **The same bytes.** The benchmark program's document and page at 0, 1, 2, 3, 50, 200 and 800 operations are equal byte for byte
  before and after; `cancho-ota`'s document and page, at the root and under `/api`, with and without a site (eight answers, the largest
  771,209 bytes), are equal byte for byte; its `routes_check.sh` passes.
* **Linear, measured** (the benchmark program, one document written 20 times more, without printing it, Apple M4 Max, median of 7):

  | operations | one document, before | one document, after |
  |---:|---:|---:|
  | 500 | 29.0 ms | 0.49 ms |
  | 1,000 | 112.6 ms | 0.98 ms |
  | 2,000 | 436.9 ms | 2.06 ms |
  | 4,000 | (not run) | 3.54 ms |
  | 8,000 | (not run) | 8.23 ms |

  Twice the operations is about twice the time (the step from 2,000 to 4,000 is 1.7 times, from 4,000 to 8,000 2.3 times).
  **Declaring is now most of a large API's start-up**: 4,000 operations take about 0.2 s to declare, because `template_takes`
  compares each new template with every earlier operation's (§19). It is not changed here; §8 is corrected.
* **In a real service:** `cancho-ota` with 179 operations writes its document and page twice at start-up. Its time from exec to the
  first answer to `GET /openapi.json` is 40.4 ms with the old writer and 14.4 ms with this one (median of 21, alternated).
* **Tests:** a new unit test, `test_the_last_words_win_and_a_path_is_its_whole_shape`, with its document derived by hand: a summary, a
  description and a parameter's description each declared twice (the last wins), and `/f/{n}.json` and `/f/{n}.yaml`, which differ
  only in a suffix of the same length, as two paths, with a second operation of the first declared after the second. It passes on the
  old writer and the new one. The 70 other unit tests pass unchanged, and `cancho fmt --check` passes.
* **End to end:** `tests/e2e.py` three ways (files, PostgreSQL 16 and PostgreSQL with a pool of 2; 35 tests each, Schemathesis
  included), `tests/guarded_e2e.py` (10), `tests/mounted_e2e.py` (14) and `tests/formed_e2e.py` (15) pass. The six authority reports
  are unchanged (`std.map` touches nothing), and `scripts/publish.sh --check` passes.
* **Mutants, six, each caught** (a script outside the repository: one at a time, the source restored and compared after each; a
  mutant is caught if a unit test fails, the benchmark's bytes differ at 0 to 800 operations, or `cancho-ota`'s routes check fails):
  the first summary winning, a path parameter never seen twice, a braced parameter's suffix left out of the shape, the default form
  never taken, a component's node off by one, and every chain in reverse. **Two survived the old tests** (the first summary winning
  and the suffix left out of the shape): no test declared words twice, or two paths that differ only in a suffix of the same length.
  The new unit test was written for them. A seventh, which linked the head and returned early, was equivalent to the code and was
  replaced.
* **The site:** the evidence page's start-up section said the writer was "still quadratic"; it is rewritten from `scripts/gen_site.py`
  with the table above. Only that page was regenerated: the generator is behind the committed `docs/index.html` (it would drop cookie
  parameters and `OPTIONS`), which is left as it is.
* **Not run here:** `benches/check.sh` (it needs `sys/epoll.h`, which macOS does not have; CI runs it on Linux).

## 22. One member for a status declared more than once

Status: **built** (designed first; §22.5 says what was built and shown), on the compiler CI pins (cancho `dee12353`).

### 22.1 What is asked for

`cancho-ota` declares the refusals every operation can answer in one place (a 403 for a token of the wrong kind), then each operation's
own (a 403 because the caller does not organise the trip). Its document has 240 operations, and 121 of them repeat a status: 127
repeats. A JSON object with a name twice is read as its last member by most parsers, with no error, so the first description is lost
to any reader but a person. OpenAPI's own validator does not see it: it is given the parsed object.

### 22.2 What there is **[read]**

`put_operation` (`src/openapi.cho`) writes a member of `responses` for each record of an answer, in the order declared, its key the
status. Nothing asks whether the status was written. No document committed here repeats one, and no test declares one twice.

### 22.3 The design

* **Two answers are the same answer** when they have the same status and the same content: the same kind of record, the same schema
  node (or the same shared response), and the same header or media type. Only their descriptions may differ.
* **The same answer is written once,** where it was first declared. Its description is each distinct description in the order declared,
  joined with `; or `. An empty one adds nothing.
* **Where nothing is repeated, the document is byte for byte what it was.**
* It is done when the document is written, walking the operation's own chain of records (§21), so declaring costs nothing more and the
  writer stays linear in the number of operations.
* **Not here:** one status with two contents (a 200 that is JSON or a stream). It is still written as two members, as before. One
  member with both media types is the right form; nothing here or in `cancho-ota` declares one.

### 22.4 Held to (fixed before the code)

* A unit test with its document derived by hand: an answer declared three times, two of them with the same words; another status
  between them; a problem response declared twice; a stream declared twice; and the same status with another schema, left apart.
* The documents of the examples and of every other test unchanged.
* `cancho-ota`'s document: no name twice in any object, 240 operations, the same members otherwise.
* Mutants of each condition, each caught.

### 22.5 As built, and what was shown

* **In `src/openapi.cho`** (959 to 1,015 lines): `answer_node`, `same_answer`, `answer_seen` and `put_answer_words`, used by
  `put_operation`. A refusal of an operation with no error form is the shared problem response, as it is written, so one declared
  beside `respond_problem` is the same answer. No public function changes. The store was republished.
* **The unit test** `test_a_status_declared_again_is_one_member`, its documents derived by hand, fails on the old writer and passes on
  this one. The 71 others pass unchanged.
* **`cancho-ota`'s document** (240 operations, 127 repeats): no name twice in any object, and, compared member by member and in order,
  the old document with each repeat joined, with no other difference.
* **Mutants, 12, each caught:** each of the four conditions of `same_answer` dropped, a formless refusal not taken for the problem
  response, words repeated, words silenced by another status's, empty words joined, the separator missing or before nothing, and a
  repeat written for a stream and for a response. Two survived the first version of the test, which gained a case for each.
* **End to end:** `tests/e2e.py` (files), `guarded_e2e.py`, `mounted_e2e.py` and `formed_e2e.py` pass, Schemathesis included; the
  authority reports of `users`, `guarded`, `mounted` and `formed` are unchanged; `scripts/publish.sh --check` and `cancho fmt --check`
  pass. The PostgreSQL examples and `benches/check.sh` were left to CI.
