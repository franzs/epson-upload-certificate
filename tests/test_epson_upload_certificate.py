"""Tests for epson_upload_certificate."""

import argparse
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import requests

import epson_upload_certificate as euc

CERT = '-----BEGIN CERTIFICATE-----\nMIIB{n}\n-----END CERTIFICATE-----\n'
KEY = '-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----\n'

FORM_PAGE = """<html><body>
<form id="input_form">
  <input type="hidden" name="INPUTT_SETUPTOKEN" value="token123">
  <input type="hidden" name="other" value="x">
  <input type="text" name="novalue">
  <select name="SEL_SSLTLSUSECERT">
    <option value="SELF-SIGNED_CERT">Self-signed</option>
    <option value="CA-SIGNED_CERT" {selected}>CA-signed</option>
  </select>
</form>
</body></html>"""


def response(
    text: str = '', url: str = 'https://printer/', cookies: dict[str, str] | None = None
) -> mock.Mock:
    """Build a fake requests.Response."""
    r = mock.Mock(spec=requests.Response)
    r.text = text
    r.url = url
    r.cookies = cookies or {}
    r.raise_for_status.return_value = None
    return r


def write(tmp_path: Path, name: str, content: str) -> str:
    path = tmp_path / name
    path.write_text(content, encoding='utf-8')
    return str(path)


# split_cert_chain


def test_split_cert_chain_single(tmp_path: Path) -> None:
    path = write(tmp_path, 'cert.pem', CERT.format(n=0))
    assert euc.split_cert_chain(path) == [CERT.format(n=0)]


def test_split_cert_chain_bundle_skips_blank_lines(tmp_path: Path) -> None:
    content = '\n'.join(CERT.format(n=i) for i in range(3))
    certs = euc.split_cert_chain(write(tmp_path, 'chain.pem', content))
    assert certs == [CERT.format(n=i) for i in range(3)]


def test_split_cert_chain_no_certs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='No certificates found'):
        euc.split_cert_chain(write(tmp_path, 'empty.pem', KEY))


def test_split_cert_chain_too_many(tmp_path: Path) -> None:
    content = ''.join(CERT.format(n=i) for i in range(euc.MAX_CHAIN_LENGTH + 1))
    with pytest.raises(ValueError, match='Too many certificates'):
        euc.split_cert_chain(write(tmp_path, 'chain.pem', content))


# validate_file


def test_validate_file_ok(tmp_path: Path) -> None:
    path = write(tmp_path, 'f', 'x')
    assert euc.validate_file(path) == path


def test_validate_file_missing(tmp_path: Path) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match='File not found'):
        euc.validate_file(str(tmp_path / 'missing'))


def test_validate_file_unreadable(tmp_path: Path) -> None:
    path = write(tmp_path, 'f', 'x')
    with (
        mock.patch('os.access', return_value=False),
        pytest.raises(argparse.ArgumentTypeError, match='File not readable'),
    ):
        euc.validate_file(path)


# validate_url


@pytest.mark.parametrize(
    ('url', 'expected'),
    [
        ('printer', 'https://printer/'),
        ('printer.example.com/', 'https://printer.example.com/'),
        ('printer:8443', 'https://printer:8443/'),
        ('https://printer', 'https://printer/'),
        ('https://printer//', 'https://printer/'),
        ('HTTPS://printer', 'https://printer/'),
        ('  https://printer  ', 'https://printer/'),
        ('https://printer/', 'https://printer/'),
        ('https://[::1]:8443', 'https://[::1]:8443/'),
    ],
)
def test_validate_url_ok(url: str, expected: str) -> None:
    assert euc.validate_url(url) == expected


@pytest.mark.parametrize(
    ('url', 'message'),
    [
        ('http://printer', 'must use https'),
        ('ftp://printer', 'must use https'),
        ('', 'has no host'),
        ('/', 'has no host'),
        ('//printer', 'has no host'),
        ('https://', 'has no host'),
        ('https://:443', 'has no host'),
        ('http:printer', 'Invalid port'),
        ('printer:abc', 'Invalid port'),
        ('https://printer/epson', 'path, query or fragment'),
        ('printer/epson/', 'path, query or fragment'),
        ('printer/?a=b', 'path, query or fragment'),
        ('printer/#top', 'path, query or fragment'),
    ],
)
def test_validate_url_invalid(url: str, message: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match=message):
        euc.validate_url(url)


# authenticate


def test_authenticate_success() -> None:
    s = mock.Mock()
    s.post.return_value = response(cookies={'EPSON_COOKIE_SESSION': 'abc'})
    euc.authenticate(s, 'https://printer/', 5, 'admin', 'secret')
    args, kwargs = s.post.call_args
    assert args[0] == 'https://printer/PRESENTATION/ADVANCED/PASSWORD/SET'
    assert kwargs['data']['INPUTT_USERNAME'] == 'admin'
    assert kwargs['data']['INPUTT_PASSWORD'] == 'secret'
    assert kwargs['timeout'] == 5


def test_authenticate_without_cookie_fails() -> None:
    s = mock.Mock()
    s.post.return_value = response()
    with pytest.raises(euc.EpsonError, match='Login failed'):
        euc.authenticate(s, 'https://printer/', 5, 'admin', 'wrong')


# form parsing


def test_get_form_data() -> None:
    s = mock.Mock()
    s.get.return_value = response(FORM_PAGE.format(selected=''))
    data = euc.get_form_data(s, 'https://printer/', 5)
    assert data == {'INPUTT_SETUPTOKEN': 'token123', 'other': 'x'}
    assert s.get.call_args.args[0].endswith(euc.URL_PATH_CA_IMPORT)


def test_get_form_data_without_token() -> None:
    s = mock.Mock()
    s.get.return_value = response('<html><form></form></html>')
    with pytest.raises(euc.EpsonError, match='Setup token not found'):
        euc.get_form_data(s, 'https://printer/', 5)


def test_get_form_data_and_ca_cert_type() -> None:
    s = mock.Mock()
    s.get.return_value = response(FORM_PAGE.format(selected='selected'))
    data = euc.get_form_data_and_ca_cert_type(s, 'https://printer/', 5)
    assert data['cert_type'] == euc.CERT_TYPE_CA
    assert data['INPUTT_SETUPTOKEN'] == 'token123'


def test_get_form_data_and_ca_cert_type_none_selected() -> None:
    s = mock.Mock()
    s.get.return_value = response(FORM_PAGE.format(selected=''))
    with pytest.raises(euc.EpsonError, match='No cert type found'):
        euc.get_form_data_and_ca_cert_type(s, 'https://printer/', 5)


def test_verify_ca_cert_type() -> None:
    s = mock.Mock()
    s.get.return_value = response(FORM_PAGE.format(selected='selected'))
    euc.verify_ca_cert_type(s, 'https://printer/', 5)


def test_verify_ca_cert_type_wrong_type() -> None:
    s = mock.Mock()
    page = FORM_PAGE.format(selected='').replace(
        'value="SELF-SIGNED_CERT"', 'value="SELF-SIGNED_CERT" selected'
    )
    s.get.return_value = response(page)
    with pytest.raises(euc.EpsonError, match='expected CA-SIGNED_CERT'):
        euc.verify_ca_cert_type(s, 'https://printer/', 5)


# upload_cert


def upload(tmp_path: Path, result_url: str) -> Any:
    s = mock.Mock()
    s.post.return_value = response(url=result_url)
    cert = write(tmp_path, 'chain.pem', CERT.format(n=0) + CERT.format(n=1))
    key = write(tmp_path, 'key.pem', KEY)
    data = {'INPUTT_SETUPTOKEN': 'token123', 'cert0': 'old', 'key': 'old'}
    euc.upload_cert(s, 'https://printer/', 5, data, cert, key)
    return s.post.call_args


def test_upload_cert_success(tmp_path: Path) -> None:
    call = upload(tmp_path, 'https://printer/X/CA_OVERWRITE_IMPORT_RESULT?result=0')
    assert call.args[0] == 'https://printer/PRESENTATIONEX/CERT/IMPORT_CHAIN'
    assert call.kwargs['files'] == {
        'key': KEY,
        'cert0': CERT.format(n=0),
        'cert1': CERT.format(n=1),
    }
    assert call.kwargs['data'] == {'INPUTT_SETUPTOKEN': 'token123', 'format': 'pem_der'}


@pytest.mark.parametrize(
    'url', ['https://printer/X/RESULT?result=5', 'https://printer/X/RESULT']
)
def test_upload_cert_failure(tmp_path: Path, url: str) -> None:
    with pytest.raises(euc.EpsonError, match='Certificate import failed'):
        upload(tmp_path, url)


# set_ca_cert_type


def test_set_ca_cert_type() -> None:
    s = mock.Mock()
    s.post.return_value = response()
    euc.set_ca_cert_type(s, 'https://printer/', 5, {'INPUTT_SETUPTOKEN': 't', 'x': 'y'})
    assert s.post.call_args.kwargs['data'] == {
        'INPUTT_SETUPTOKEN': 't',
        'SEL_SSLTLSUSECERT': euc.CERT_TYPE_CA,
    }


# wait_for_reauthentication


def test_wait_for_reauthentication_retries() -> None:
    s = mock.Mock()
    s.post.side_effect = [
        requests.ConnectionError(),
        response(),
        response(cookies={'EPSON_COOKIE_SESSION': 'abc'}),
    ]
    with mock.patch('time.sleep') as sleep:
        euc.wait_for_reauthentication(s, 'https://printer/', 5, 'a', 'p')
    assert s.post.call_count == 3
    assert sleep.call_count == 2


def test_wait_for_reauthentication_timeout() -> None:
    s = mock.Mock()
    s.post.side_effect = requests.ConnectionError()
    with (
        mock.patch('time.sleep'),
        mock.patch('time.monotonic', side_effect=[0.0, 0.0, 10.0]),
        pytest.raises(TimeoutError),
    ):
        euc.wait_for_reauthentication(
            s, 'https://printer/', 5, 'a', 'p', total_wait_time=5
        )


# main


def test_main_without_password(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cert = write(tmp_path, 'cert.pem', CERT.format(n=0))
    key = write(tmp_path, 'key.pem', KEY)
    monkeypatch.delenv('EPSON_CERT_UPLOAD_PASSWORD', raising=False)
    monkeypatch.setattr(
        'sys.argv', ['prog', '--url', 'https://p/', '--cert', cert, '--key', key]
    )
    with pytest.raises(SystemExit) as exc:
        euc.main()
    assert exc.value.code == 1
    assert 'EPSON_CERT_UPLOAD_PASSWORD' in capsys.readouterr().err


def test_main_rejects_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cert = write(tmp_path, 'cert.pem', CERT.format(n=0))
    key = write(tmp_path, 'key.pem', KEY)
    monkeypatch.setattr(
        'sys.argv', ['prog', '--url', 'http://p/', '--cert', cert, '--key', key]
    )
    with pytest.raises(SystemExit) as exc:
        euc.main()
    assert exc.value.code == 2
    assert 'URL must use https' in capsys.readouterr().err


def test_main_version(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr('sys.argv', ['epson-upload-certificate', '-V'])
    with (
        mock.patch('epson_upload_certificate.version', return_value='1.2.3'),
        pytest.raises(SystemExit) as exc,
    ):
        euc.main()
    assert exc.value.code == 0
    assert capsys.readouterr().out == 'epson-upload-certificate 1.2.3\n'


# get_version


def test_get_version_not_installed() -> None:
    with mock.patch(
        'epson_upload_certificate.version', side_effect=PackageNotFoundError
    ):
        assert euc.get_version() == 'unknown'
