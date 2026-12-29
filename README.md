# OPEN API clients

The official clients for the [OPEN partner API](https://partner.openpb.org/), for platforms, club systems, and tournament tools that send matches to OPEN or read ratings from it.

| Language | Package | How to use it |
| --- | --- | --- |
| Python 3.11 or newer | `openpickleball-client` on PyPI | [python/README.md](python/README.md) |
| TypeScript, on Node 22.18 or newer | `@openpickleball/client` on npm | [typescript/README.md](typescript/README.md) |

Both do the same:

- typed calls for every partner operation, and only those
- an access token, asked for once, used again, and replaced before it expires
- one wait after a 429, for as long as OPEN asks
- one error type, with the status, the stable `code`, and the invalid fields

**Pilot ratings only.** No official OPEN rating is live. Pilot ratings are unofficial and can change. Confirmed matches sent during the pilot carry over and count toward official ratings. Sandbox matches never do. Every rating the API serves today is a pilot rating. Show the label "Pilot rating" and the rating's reliability beside it, and never present it as an official OPEN rating. [What the pilot means](https://partner.openpb.org/#the-pilot) says more.

**For servers only.** The clients send your client secret. Never put it in a browser or a mobile app.

## Versions

A client has the same version as the OPEN API release it was built from. Both packages are published, on [PyPI](https://pypi.org/project/openpickleball-client/) and [npm](https://www.npmjs.com/package/@openpickleball/client). To build them yourself, see [CONTRIBUTING.md](CONTRIBUTING.md).

Try them without an account in the [partner sandbox](https://partner.openpb.org/guides/sandbox/), which runs on your own machine with made-up data.

## How it works

The calls and types are generated from the signed OpenAPI document of each backend release. A small hand-written layer adds the tokens, the waiting, and the errors. Generated code is not in this repository. [ADR 0142](https://github.com/openpickleball/backend/blob/main/docs/adr/0142-generated-partner-clients.md) records why.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report a security problem as the organization's [security policy](https://github.com/openpickleball/.github/blob/main/SECURITY.md) says, never in an issue.

## License

[Apache-2.0](LICENSE). The Python package also holds code from openapi-python-client's templates, under the MIT License ([notice](python/THIRD_PARTY_NOTICES)).
