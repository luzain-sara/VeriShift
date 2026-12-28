# IBM Z Xplore: read-only connection with certificate checking on

**No authenticated request has been made yet.** Only TLS handshakes, without credentials (2026-12-29).

Endpoint `https://204.90.115.200:10443/zosmf/` (IBM Z Xplore challenge VSC1); your Z userid and
password.

The course document says the certificate is self-signed and tells students to set
`rejectUnauthorized` to `false`. It publishes no fingerprint, authority file or host name, so the
server's identity **cannot be checked independently** yet. Do not sign in until the fingerprint below
is confirmed, or the account owner accepts trust on first use.

## Why `rejectUnauthorized: false` is not needed

The certificate is issued by the system's own "z/OSMF CertAuth for Security Domain" to
`S0W1.DAL-EBIS.IHOST.COM`, with no IP entry. It verifies when that authority is trusted **and** the
host is given by that name (checked with Python and Node; a wrong name is refused).

1. Save the authority (both certificates the server sends):
   `openssl s_client -connect 204.90.115.200:10443 -showcerts </dev/null | awk '/BEGIN CERT/{p=1} p; /END CERT/{p=0}' > zxplore-ca.pem`
2. Authority SHA-256, as first seen: `82:83:2A:8F:8F:53:B4:19:48:23:01:55:72:AA:2C:D6:C0:3A:06:52:83:26:56:0D:84:0A:F2:CF:FC:9E:12:74`. This is trust on first use; IBM has not confirmed it.
3. Add to the hosts file (needs administrator): `204.90.115.200 S0W1.DAL-EBIS.IHOST.COM`

## The certificate has no subject alternative name

Checked without signing in, 2026-12-29:

- Neither the server certificate (`CN=S0W1.DAL-EBIS.IHOST.COM`, SHA-256
  `97:46:1C:B2:95:D2:6A:7D:2C:18:33:1D:48:78:A7:3E:22:F6:84:E2:11:27:EE:83:39:B8:6A:1E:80:D7:83:B2`) nor its
  authority has any X.509 extension, so there is no SAN at all.
- A host name therefore matches only through the old Common Name fallback. Python 3.11 (OpenSSL 3.0.13, the
  default context) and Node 24 both use it and accept that name. With Python's fallback turned off
  (`hostname_checks_common_name = False`) the same handshake fails with a host name mismatch.
- The IP address is rejected, and so is another name. Clients must use the certificate's name.
- Implication: verification is still on, but it depends on behaviour that current standards (RFC 9525) no
  longer allow and that another client may not have. It says nothing about who issued the certificate:
  that still rests on the unconfirmed authority fingerprint above.

## Connect through the backend

Direct connector (set the password yourself; never in chat or git):

    VERISHIFT_ZOSMF_URL=https://S0W1.DAL-EBIS.IHOST.COM:10443
    VERISHIFT_ZOSMF_CA_FILE=<path to zxplore-ca.pem>
    VERISHIFT_ZOSMF_USER=<Z userid>
    VERISHIFT_ZOSMF_PASSWORD=<password>
    VERISHIFT_ZOSMF_ALLOWED_DATASETS=["<Z userid>.**"]

Or the Zowe adapter (`docs/v2/ZOWE.md`): profile host `S0W1.DAL-EBIS.IHOST.COM`,
`rejectUnauthorized: true`, and `NODE_EXTRA_CA_CERTS=<path to zxplore-ca.pem>`. The adapter refuses a
profile with `rejectUnauthorized: false`.

## Check, reads only

`POST /api/mainframe/test`, then `GET /api/mainframe/datasets`,
`.../datasets/{dataset}/members`, `.../members/{member}`. Upload what was read with
`POST /api/projects/{id}/import` and ask `GET /api/projects/{id}/workflow` whether it can run.

## Limits

- Sequential datasets and members can be read byte for byte ([DATASET_CONTENT.md](DATASET_CONTENT.md));
  this has not been tried against Z Xplore from this machine. Imported data is preserved, not executed.
- Connect picks libraries by the last qualifier: `.CBL`/`.COBOL`/`.SOURCE`, `.CPY`/`.COPYLIB`,
  `.JCL`/`.CNTL`/`.PROCLIB`.
- Retrieved code does not necessarily compile under GnuCOBOL.

## IBM Z Open Editor sample (`IBM/zopeneditor-sample` 8f98353, Apache-2.0)

A repository import, not a mainframe retrieval. **It does not run in VeriShift.**

- `JCL/RUN.jcl` compiles and links on z/OS: `SET` symbols, `PARM=`, members and compiler datasets
  are unsupported.
- Even with a one-step JCL for `SAM1`: `CALL SAM2` goes through a data item (`dynamic_call`) and
  `COPY ... REPLACING` is unsupported.
- Also expected to block it (not tried): variable-length records, and a report that prints today's
  date, which parity would see as a difference.
