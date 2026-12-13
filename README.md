# Epson Printer/Scanner TLS Certificate Upload Tool

A Python script to automate the upload of TLS certificates to Epson network printers and scanners via their web interface.

## Description

This tool automates the process of uploading TLS certificates to Epson printers or scanners that support HTTPS administration. It handles authentication, certificate splitting (Epson devices require certificate chains to be split into individual certificates), and validation of the upload process.

> [!NOTE]
>
> This tool works by automating the printer's web interface. If Epson changes the web interface structure in future firmware updates, the script may need to be updated accordingly.

## Credit

The idea and the original Python script come from [Fazal Majid](https://blog.majid.info/). He did all the hard initial work and published it here:
[Automating Epson SSL/TLS certificate renewal](https://blog.majid.info/epson-certificates/)

## Features

- Automated certificate upload via Epson's web interface
- Supports certificate chains (up to 4 certificates)
- Secure credential handling via environment variables
- Configurable request timeout
- Comprehensive error handling and validation
- PEM format support

## Requirements

- Python 3.10 or higher

## Installation

Install from PyPI, e.g. with [pipx](https://pipx.pypa.io/) or [uv](https://docs.astral.sh/uv/):

```bash
pipx install epson-upload-certificate
# or
uv tool install epson-upload-certificate
```

## Usage

### Example Usage

```bash
export EPSON_CERT_UPLOAD_USERNAME="admin"
export EPSON_CERT_UPLOAD_PASSWORD="your_password"

epson-upload-certificate \
  --url https://printer.example.com \
  --cert /path/to/certificate.pem \
  --key /path/to/private-key.pem
```

> [!WARNING]
>
> After uploading a certificate to the device, communication with the device will be interrupted for a few seconds while it applies the new certificate.

### Command Line Options

- `--url`: Base URL of the Epson printer/scanner (required). Only `https` is allowed and the URL must not contain a path; if the scheme is omitted (e.g. `printer.example.com`), `https://` is assumed
- `--cert`: Path to the certificate file (required)
- `--key`: Path to the private key file (required)
- `--timeout`: Request timeout in seconds (default: 30)
- `--insecure`: Never verify the TLS certificate of the device, even when a CA-signed certificate is active
- `-V`, `--version`: Print the version and exit

### Environment Variables

The following environment variables are used:

- `EPSON_CERT_UPLOAD_USERNAME`: Admin username for the printer/scanner (optional: leave unset or empty for devices without an administrator name, where you log in with the password alone)
- `EPSON_CERT_UPLOAD_PASSWORD`: Admin password for the printer/scanner (required)

## Certificate Requirements

- **Format**: PEM
- **Certificate Chain**: Maximum of 4 certificates
- **Private Key**: Must match the certificate
- **Bundled Certificates**: Supported (automatically split)

> [!NOTE]
>
> Let's Encrypt certificates work fine. Use `fullchain.pem` with `--cert` and `privkey.pem` with `--key`.

## Troubleshooting

### "Login failed at … (no session cookie received)"

- Verify your username and password are correct
- After a failed login, the device may refuse further logins for a short while; wait a minute and try again
- Ensure the device's web interface is accessible

### "Certificate import failed at … (result code: …)"

- The device rejected the uploaded files; a result code other than `0` means failure (e.g. `5` for a certificate that does not match the private key)
- Verify that the certificate and the private key belong together

### "Setup token not found in form"

- The device's web interface may have changed
- Check if your device model is supported

### "Too many certificates (…), maximum is 4"

- The script uploads a maximum of 4 certificates in the chain
- Remove intermediate certificates if possible

### Connection timeout

- Increase the timeout with `--timeout 60`
- Check network connectivity to the device

### "No certificates found in file"

- Verify the certificate file is in PEM format
- Ensure the file contains `BEGIN CERTIFICATE` and `END CERTIFICATE` markers

## Tested Devices

This script has been tested with the following Epson devices:

- EcoTank ET-16600
- WorkForce DS-730N
- WorkForce Pro WF-C5890 Series

If you successfully use this with other Epson models, please open an issue or PR to add it to the list!

## Development

The project is managed with [uv](https://docs.astral.sh/uv/). Run the checks locally:

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest --cov
```

The tests in `tests/` use a mocked HTTP session, so no device is needed.

Releases are created automatically from merged pull requests; pull request titles follow [Conventional Commits](https://www.conventionalcommits.org/) (e.g. `fix: handle missing session cookie`).

## License

This project is licensed under the GNU General Public License v3.0 - see the [LICENSE](LICENSE) file for details.

## Disclaimer

This is an unofficial tool and is not affiliated with or endorsed by Epson. Use at your own risk. Always back up your printer configuration before making changes.
