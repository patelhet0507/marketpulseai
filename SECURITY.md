# Security policy

## Supported versions

The `main` branch of this repository is the supported version. This is a
personal research project without a long-term support policy.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Use GitHub's
private vulnerability reporting on this repository (Security tab → "Report a
vulnerability"), or contact the repository owner through their GitHub profile.

Include:

- affected component/version,
- reproduction steps,
- impact assessment,
- whether any credential or personal data may have been exposed.

## Scope

In scope: the FastAPI backend, React dashboard, authentication
(API key / experiment tokens), CSV/data imports, the Colab job exchange and the
optional AI Studio Node adapter.

Out of scope: vulnerabilities in third-party providers or models, and
misconfiguration of a user's own deployment (for example exposing the database
publicly).

## Credential handling

- Never commit `.env` files, API keys, Firebase service accounts or device
  tokens.
- Experiment tokens are stored hashed server-side and shown once.
- If a credential is exposed, rotate it immediately; assume it is compromised.
- Frontend code receives only public `VITE_*` configuration.

## More detail

The full threat model, known limitations and production checklist are in
[`docs/SECURITY.md`](docs/SECURITY.md).
