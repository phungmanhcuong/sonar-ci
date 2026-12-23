# Security

The workflow receives a SonarQube token from the calling repository. A change that could print a token, or run code of a
pull request while it can read one, is a security problem.

## Reporting a vulnerability

Please do not put exploit details in a public issue. Open an issue titled "Security contact" with no details, and
the maintainer will reply with a private channel. Then send the commit, what you observed, and how to reproduce it.
