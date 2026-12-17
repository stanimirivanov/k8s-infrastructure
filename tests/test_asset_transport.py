"""Exercise the shared transport without network access."""

import unittest
from unittest.mock import patch
from urllib.error import URLError

from src.k8s_infrastructure_provider.assets import _transport as asset_transport
from tests.fixtures.asset_http import FixtureResponse

URL = "https://raw.githubusercontent.com/example/repo/v1/asset"
RELEASE = "https://github.com/example/repo/releases/download/v1/asset"
CDN = "https://release-assets.githubusercontent.com/asset?sig=private"
DIGEST = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


class Response(FixtureResponse):
    def __init__(self, data=b"", *, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class AssetTransportTests(unittest.TestCase):
    def test_transfer_exit_codes_are_fixed_and_unknown_status_is_generic(self):
        for status, expected in (
            (10, "url"),
            (11, "redirect"),
            (12, "network"),
            (13, "timeout"),
            (14, "size"),
            (15, "digest"),
            (16, "worker"),
            (17, "worker"),
            (-9, "worker"),
        ):
            with (
                self.subTest(status=status),
                patch.object(asset_transport.subprocess, "run") as worker,
            ):
                worker.return_value.returncode = status
                with self.assertRaises(asset_transport.DownloadError) as failed:
                    asset_transport.fetch_assets([(URL, DIGEST)], limit=3)
                self.assertEqual(failed.exception.failure.name.lower(), expected)

    def test_invalid_bounds_are_refused_before_starting_any_worker(self):
        for limit, transfer, operation, reason in (
            (-2, 1, 1, asset_transport.Failure.SIZE),
            (1, float("inf"), 1, asset_transport.Failure.TIMEOUT),
            (1, 1, float("nan"), asset_transport.Failure.TIMEOUT),
        ):
            with (
                self.subTest(limit=limit, transfer=transfer, operation=operation),
                patch.object(asset_transport.subprocess, "run") as worker,
            ):
                with self.assertRaises(asset_transport.DownloadError) as failed:
                    asset_transport.fetch_assets(
                        [(URL, DIGEST)],
                        limit=limit,
                        transfer_timeout=transfer,
                        operation_timeout=operation,
                    )
                self.assertIs(failed.exception.failure, reason)
                worker.assert_not_called()

    def test_exact_bytes_without_content_length(self):
        with patch.object(asset_transport, "_open", return_value=Response(b"abc")):
            self.assertEqual(asset_transport.transfer(URL, DIGEST, 3), b"abc")

    def test_stream_failures_are_distinct(self):
        for response, failure in (
            (Response(b"abcd"), asset_transport.Failure.SIZE),
            (Response(**{"Content-Length": "4"}), asset_transport.Failure.SIZE),
            (Response(b"ab", **{"Content-Length": "3"}), asset_transport.Failure.NETWORK),
            (Response(b"ab"), asset_transport.Failure.DIGEST),
            (Response(b"xyz"), asset_transport.Failure.DIGEST),
            (Response(status=503), asset_transport.Failure.NETWORK),
        ):
            with (
                self.subTest(failure=failure, response=response),
                patch.object(asset_transport, "_open", return_value=response),
                self.assertRaises(asset_transport.DownloadError) as failed,
            ):
                asset_transport.transfer(URL, DIGEST, 3)
            self.assertIs(failed.exception.failure, failure)

    def test_approved_release_redirect_does_not_read_the_redirect_body(self):
        redirect = Response(status=302, Location=CDN)
        with (
            patch.object(redirect, "read", side_effect=AssertionError("redirect body read")),
            patch.object(
                asset_transport, "_open", side_effect=[redirect, Response(b"abc")]
            ) as opened,
        ):
            result = asset_transport.transfer(RELEASE, DIGEST, 3)
        self.assertEqual(result, b"abc")
        self.assertEqual([call.args[0] for call in opened.call_args_list], [RELEASE, CDN])
        self.assertTrue(redirect.closed)

    def test_unapproved_or_repeated_redirect_is_refused_before_following(self):
        for initial, destination, responses in (
            (RELEASE, "http://release-assets.githubusercontent.com/asset", []),
            (RELEASE, "https://release-assets.githubusercontent.com.evil.test/asset", []),
            (RELEASE, "https://private@release-assets.githubusercontent.com/asset", []),
            (RELEASE, "https://release-assets.githubusercontent.com:443/asset", []),
            (RELEASE, "//release-assets.githubusercontent.com/asset", []),
            (RELEASE, "", []),
            (URL, CDN, []),
            (RELEASE, CDN, [Response(status=302, Location=CDN)]),
        ):
            with (
                self.subTest(initial=initial, destination=destination),
                patch.object(
                    asset_transport,
                    "_open",
                    side_effect=[Response(status=302, Location=destination), *responses],
                ) as opened,
                self.assertRaisesRegex(
                    asset_transport.DownloadError, "^Upstream asset redirect refused$"
                ),
            ):
                asset_transport.transfer(initial, DIGEST, 3)
            self.assertEqual(opened.call_count, 1 + len(responses))

    def test_unapproved_initial_url_is_refused_without_opening_it(self):
        with (
            patch.object(asset_transport, "_open") as opened,
            self.assertRaisesRegex(asset_transport.DownloadError, "^Upstream asset URL refused$"),
        ):
            asset_transport.transfer("https://example.test/asset?sig=private", DIGEST, 3)
        opened.assert_not_called()

    def test_network_and_socket_timeout_errors_do_not_report_private_values(self):
        for error, failure in (
            (URLError(f"failed to retrieve {CDN}"), asset_transport.Failure.NETWORK),
            (URLError(TimeoutError(CDN)), asset_transport.Failure.TIMEOUT),
            (TimeoutError(CDN), asset_transport.Failure.TIMEOUT),
        ):
            with (
                self.subTest(failure=failure),
                patch.object(asset_transport, "_open", side_effect=error),
                self.assertRaises(asset_transport.DownloadError) as failed,
            ):
                asset_transport.transfer(RELEASE, DIGEST, 3)
            self.assertIs(failed.exception.failure, failure)
            self.assertEqual(str(failed.exception), failure.value)
