# Changelog

## Unreleased

- Restrict notice/weather listeners to explicit interfaces and caller IPs (loopback-only by default), with optional bearer-token access for other callers and boundary/scene tests. Thanks to Reddit u/Legitimate-Tax-8922 for identifying the overbroad CGNAT trust.