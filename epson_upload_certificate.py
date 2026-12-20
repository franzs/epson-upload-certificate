#!/usr/bin/env python3

"""Epson Printer/Scanner TLS Certificate Upload Tool"""

import argparse
import os
import sys
import time
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse, urlsplit

import html5lib
import requests
import urllib3

URL_PATH_AUTHENTICATE = 'PRESENTATION/ADVANCED/PASSWORD/SET'
URL_PATH_CA_CERT_STATUS = 'PRESENTATION/ADVANCED/NWS_CERT_SSLTLS/TOP'
URL_PATH_CA_IMPORT = 'PRESENTATION/ADVANCED/NWS_CERT_SSLTLS/CA_IMPORT'
URL_PATH_SET_CA_TYPE = 'PRESENTATION/ADVANCED/NWS_CERT_SSLTLS/SET'
URL_PATH_UPLOAD_CERT = 'PRESENTATIONEX/CERT/IMPORT_CHAIN'

CERT_TYPE_CA = 'CA-SIGNED_CERT'
CERT_TYPE_SELF_SIGNED = 'SELF-SIGNED_CERT'

REAUTH_TOTAL_WAIT_TIME = 120.0  # seconds
REAUTH_POLL_INTERVAL = 5.0  # seconds

MAX_CHAIN_LENGTH = 4


class EpsonError(Exception):
    """Raised when printer returns unexpected response."""


def authenticate(
    s: requests.Session, url: str, timeout: float, username: str, password: str
) -> None:
    """Authenticate to the Epson web ui to retrieve a session cookie."""
    set_url = urljoin(url, URL_PATH_AUTHENTICATE)

    r = s.post(
        set_url,
        data={
            'INPUTT_USERNAME': username,
            'access': 'https',
            'INPUTT_PASSWORD': password,
            'INPUTT_ACCSESSMETHOD': 0,
            'INPUTT_DUMMY': '',
            # Hidden field of the login form. Newer Web Config versions
            # (seen on the WF-C5890 Series) answer 404 without it.
            'SEL_SESSIONTYPE': 'ADMIN',
        },
        timeout=timeout,
    )
    r.raise_for_status()

    # The device answers with HTTP 200 whether the login succeeds or not. Only a
    # successful login sets a session cookie (EPSON_COOKIE_SESSION); a wrong
    # password or a temporary lockout does not.
    if not r.cookies:
        raise EpsonError(f'Login failed at {set_url} (no session cookie received)')


def _fetch_and_parse_form(
    s: requests.Session, url: str, timeout: float, url_path: str
) -> tuple[dict[str, str], Any]:
    """Fetch a form page and return its hidden input data and parsed HTML tree."""
    form_url = urljoin(url, url_path)

    r = s.get(form_url, timeout=timeout)
    r.raise_for_status()

    tree = html5lib.parse(r.text, namespaceHTMLElements=False)
    data = {}
    for f in tree.findall('.//input'):
        if 'name' in f.attrib and 'value' in f.attrib:
            data[f.attrib['name']] = f.attrib['value']

    if 'INPUTT_SETUPTOKEN' not in data:
        raise EpsonError(f'Setup token not found in form at {form_url}')

    return data, tree


def get_form_data(s: requests.Session, url: str, timeout: float) -> dict[str, str]:
    """Fetch a form page and return its hidden input fields."""
    data, _ = _fetch_and_parse_form(s, url, timeout, URL_PATH_CA_IMPORT)

    return data


def get_form_data_and_ca_cert_type(
    s: requests.Session, url: str, timeout: float
) -> dict[str, str]:
    """Fetch the CA cert status page and return form data including the active cert type."""
    data, tree = _fetch_and_parse_form(s, url, timeout, URL_PATH_CA_CERT_STATUS)

    cert_type = None

    for form in tree.iter('form'):
        if form.get('id') == 'input_form':
            # Find selected option within this form
            for option in form.iter('option'):
                if option.get('selected') is not None:
                    cert_type = option.get('value')
                    break
            break

    if cert_type:
        data['cert_type'] = cert_type
    else:
        raise EpsonError('No cert type found.')

    return data


def split_cert_chain(cert_path: str) -> list[str]:
    """Split a PEM file into its individual certificate components."""
    with open(cert_path, encoding='utf-8') as f:
        lines = f.readlines()

    certs: list[str] = []
    current: list[str] = []

    for line in lines:
        if line.strip():
            current.append(line)
            if 'END CERTIFICATE' in line:
                certs.append(''.join(current))
                current = []

    if not certs:
        raise ValueError('No certificates found in file')
    if len(certs) > MAX_CHAIN_LENGTH:
        raise ValueError(
            f'Too many certificates ({len(certs)}), maximum is {MAX_CHAIN_LENGTH}'
        )

    return certs


def upload_cert(
    s: requests.Session,
    url: str,
    timeout: float,
    data: dict[str, str],
    cert: str,
    key: str,
) -> None:
    """Upload certificates and key."""
    post_data = {**data, 'format': 'pem_der'}

    post_data.pop('cert0', None)
    post_data.pop('cert1', None)
    post_data.pop('cert2', None)
    post_data.pop('key', None)

    certs = split_cert_chain(cert)

    with open(key, encoding='utf-8') as key_file:
        files = {
            'key': key_file.read(),
        }

    for certno, cert_pem in enumerate(certs):
        files[f'cert{certno}'] = cert_pem

    upload_url = urljoin(url, URL_PATH_UPLOAD_CERT)

    r = s.post(upload_url, files=files, data=post_data, timeout=timeout)
    r.raise_for_status()

    # The device redirects to the form's return_path with a numeric result code,
    # e.g. CA_OVERWRITE_IMPORT_RESULT?result=0. 0 means success; any other value
    # is an error (e.g. 5 for a certificate that does not match the key).
    result = parse_qs(urlparse(r.url).query).get('result', [None])[0]
    if result != '0':
        raise EpsonError(
            f'Certificate import failed at {upload_url} (result code: {result})'
        )


def wait_for_reauthentication(
    s: requests.Session,
    url: str,
    timeout: float,
    username: str,
    password: str,
    total_wait_time: float = REAUTH_TOTAL_WAIT_TIME,
    poll_interval: float = REAUTH_POLL_INTERVAL,
) -> None:
    """Wait until authentication succeeds."""
    start_time = time.monotonic()

    while time.monotonic() - start_time < total_wait_time:
        try:
            # Clear any old session cookies that might be invalid after the restart
            s.cookies.clear()

            # Attempt to authenticate. This is our "health check".
            authenticate(s, url, timeout, username, password)

            # If authentication succeeds, the service is up.
            return
        except (requests.exceptions.RequestException, EpsonError):
            # This is expected while the service is restarting.
            pass

        time.sleep(poll_interval)

    # If the loop completes without returning, we've timed out.
    raise TimeoutError(
        f'Service did not become available within {total_wait_time} seconds.'
    )


def set_ca_cert_type(
    s: requests.Session, url: str, timeout: float, data: dict[str, str]
) -> None:
    """Set CA certificate type to CA-signed."""
    post_data = {
        'INPUTT_SETUPTOKEN': data['INPUTT_SETUPTOKEN'],
        'SEL_SSLTLSUSECERT': CERT_TYPE_CA,
    }

    set_url = urljoin(url, URL_PATH_SET_CA_TYPE)

    r = s.post(set_url, data=post_data, timeout=timeout)
    r.raise_for_status()


def verify_ca_cert_type(s: requests.Session, url: str, timeout: float) -> None:
    """Check that the device is set to use the CA-signed certificate."""
    data = get_form_data_and_ca_cert_type(s, url, timeout)

    if data['cert_type'] != CERT_TYPE_CA:
        raise EpsonError(
            f'Certificate type is {data["cert_type"]}, expected {CERT_TYPE_CA}'
        )


def validate_file(path: str) -> str:
    """Validate that file exists and is readable."""
    if not os.path.isfile(path):
        raise argparse.ArgumentTypeError(f'File not found: {path}')

    if not os.access(path, os.R_OK):
        raise argparse.ArgumentTypeError(f'File not readable: {path}')

    return path


def validate_url(url: str) -> str:
    """Validate the base URL of the device and return it normalized.

    The scheme defaults to https if none is given; any other scheme is
    rejected. The URL must not contain a path, query or fragment: the web
    interface of the device lives at the root path. The result is returned
    as scheme and host (and port, if given) followed by a single slash.
    """
    normalized = url.strip()
    if '://' not in normalized:
        normalized = f'https://{normalized}'

    parts = urlsplit(normalized)
    if parts.scheme.lower() != 'https':
        raise argparse.ArgumentTypeError(f'URL must use https: {url}')

    try:
        parts.port  # noqa: B018 - raises ValueError on an invalid port
    except ValueError:
        raise argparse.ArgumentTypeError(f'Invalid port in URL: {url}') from None

    if not parts.hostname:
        raise argparse.ArgumentTypeError(f'URL has no host: {url}')

    if parts.path.strip('/') or parts.query or parts.fragment:
        raise argparse.ArgumentTypeError(
            f'URL must not contain a path, query or fragment: {url}'
        )

    return f'{parts.scheme}://{parts.netloc}/'


def get_version() -> str:
    """Return the version of the installed package."""
    try:
        return version('epson-upload-certificate')
    except PackageNotFoundError:
        return 'unknown'


def main() -> None:
    """Main method run when executing the file from console."""
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='Upload SSL/TLS certificate to Epson printer'
    )

    parser.add_argument(
        '--url',
        required=True,
        type=validate_url,
        help='Base URL of the Epson printer, https only and without a path; '
        'the scheme may be omitted '
        '(e.g., myepson.example.com or https://myepson.example.com/)',
    )
    parser.add_argument(
        '--cert', required=True, type=validate_file, help='Path to the certificate file'
    )
    parser.add_argument(
        '--key', required=True, type=validate_file, help='Path to the private key file'
    )
    parser.add_argument(
        '--timeout',
        type=float,
        default=30,
        help='Request timeout in seconds (default: 30)',
    )
    parser.add_argument(
        '--insecure',
        action='store_true',
        help='Never verify the TLS certificate of the device, also when a '
        'CA-signed certificate is active (for a device that presents an '
        'incomplete chain)',
    )
    parser.add_argument(
        '-V', '--version', action='version', version=f'%(prog)s {get_version()}'
    )

    args = parser.parse_args()

    # Get credentials from environment variables
    # The administrator name may be empty: some devices have no administrator
    # name set and are logged in to with the password alone.
    username = os.environ.get('EPSON_CERT_UPLOAD_USERNAME', '')
    password = os.environ.get('EPSON_CERT_UPLOAD_PASSWORD')

    if not password:
        print(
            'Error: EPSON_CERT_UPLOAD_PASSWORD environment variable not set',
            file=sys.stderr,
        )
        sys.exit(1)

    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    s = requests.Session()
    s.verify = False

    # authenticate
    try:
        authenticate(s, args.url, args.timeout, username, password)
    except (requests.RequestException, EpsonError) as e:
        print(f'Authentication attempt failed: {e}', file=sys.stderr)
        sys.exit(1)

    # get CA cert type
    try:
        data = get_form_data_and_ca_cert_type(s, args.url, args.timeout)
    except (requests.RequestException, EpsonError) as e:
        print(f'Getting data from form failed: {e}', file=sys.stderr)
        sys.exit(1)

    cert_type = data['cert_type']

    if cert_type == CERT_TYPE_CA and not args.insecure:
        s.verify = True

    # get the cert update form iframe and its token
    try:
        data = get_form_data(s, args.url, args.timeout)
    except (requests.RequestException, EpsonError) as e:
        print(f'Getting data from form failed: {e}', file=sys.stderr)
        sys.exit(1)

    # upload key and certs
    try:
        upload_cert(s, args.url, args.timeout, data, args.cert, args.key)
    except (EpsonError, requests.RequestException, ValueError) as e:
        print(f'Uploading certificate failed: {e}', file=sys.stderr)
        sys.exit(1)

    # check if we need to switch cert type
    if cert_type == CERT_TYPE_SELF_SIGNED:
        # wait for the service to come back online by polling and reauthenticate
        try:
            wait_for_reauthentication(s, args.url, args.timeout, username, password)
        except TimeoutError as e:
            print(f'Waiting for reauthentication failed: {e}', file=sys.stderr)
            sys.exit(1)

        # Fetch fresh form data after restart — previous token is stale
        try:
            data = get_form_data_and_ca_cert_type(s, args.url, args.timeout)
        except (requests.RequestException, EpsonError) as e:
            print(f'Getting data from form failed: {e}', file=sys.stderr)
            sys.exit(1)

        # set CA cert type
        try:
            set_ca_cert_type(s, args.url, args.timeout, data)
        except (EpsonError, requests.RequestException) as e:
            print(f'Setting CA certificate type failed: {e}', file=sys.stderr)
            sys.exit(1)

        # wait for the service to restart with the CA-signed certificate
        try:
            wait_for_reauthentication(s, args.url, args.timeout, username, password)
            verify_ca_cert_type(s, args.url, args.timeout)
        except (TimeoutError, EpsonError, requests.RequestException) as e:
            print(f'Verifying CA certificate type failed: {e}', file=sys.stderr)
            sys.exit(1)

    print('Epson certificate successfully uploaded to printer.')


if __name__ == '__main__':
    main()
