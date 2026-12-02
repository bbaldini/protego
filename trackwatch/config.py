"""Fleet configuration shared by the simulator and the server (demo values)."""

SITES = {
    "node-01": "Site A - North junction",
    "node-02": "Site B - Station yard",
    "node-03": "Site C - Level crossing km 12+400",
}


GATEWAYS = {"ixl-gw": "Interlocking diagnostic gateway (one-way)"}


def dev_keys() -> dict[str, tuple[str, bytes]]:
    """Demo key table: key_id -> (bound node_id, secret).

    Production: per-node keys provisioned at manufacturing into a secure
    element and rotated over the air (docs/04-cybersecurity.md, SEC-07).
    """
    return {f"k-{n}": (n, f"demo-secret-{n}".encode()) for n in [*SITES, *GATEWAYS]}
