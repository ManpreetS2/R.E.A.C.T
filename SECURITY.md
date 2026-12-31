# Security

Please report a security problem privately: on the repository's **Security** tab, choose **Report a vulnerability**. Do not put keys, tokens or private records in a public issue.

* The current `main` branch gets fixes. `v1.0.0` is a frozen research release and stays as it was published.
* Live, paid model calls are off in the code (`LIVE_CALLS_PERMITTED = False`). No key belongs in this repository; pushes that contain one are blocked.
* The files under `docs/assets/v1-evidence/` are a record of an old environment, not something to install. Dependency alerts for them are answered, not patched.
