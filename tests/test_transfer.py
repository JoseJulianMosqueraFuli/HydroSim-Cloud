import base64
import hashlib
import sys
import unittest
from unittest.mock import Mock, patch

from hydrosim.analytics import synthetic
from hydrosim.transfer import upload


class ClientError(Exception):
    def __init__(self, code):
        self.response = {"ResponseMetadata": {"HTTPStatusCode": code}}


class TransferTests(unittest.TestCase):
    def setUp(self):
        data = synthetic(1)
        digest = hashlib.sha256(data)
        self.args = (data, digest.hexdigest(), "lab-bucket", "123456789012", "us-east-1")
        self.s3 = Mock()
        self.s3.head_object.return_value = {
            "ContentLength": len(data), "ChecksumSHA256": base64.b64encode(digest.digest()).decode(),
        }
        sdk = Mock()
        sdk.client.return_value = self.s3
        modules = patch.dict(sys.modules, {
            "boto3": sdk, "botocore": Mock(), "botocore.config": Mock(),
            "botocore.exceptions": Mock(BotoCoreError=ConnectionError, ClientError=ClientError),
        })
        modules.start()
        self.addCleanup(modules.stop)

    def test_verified_upload_and_idempotent_replay(self):
        report = upload(*self.args)
        self.assertTrue(report["verified"] and report["created"])
        call = self.s3.put_object.call_args.kwargs
        self.assertEqual(call["IfNoneMatch"], "*")
        self.assertEqual(call["Body"], self.args[0])
        self.assertEqual(call["Key"], f"analytics/raw/{self.args[1]}/events.jsonl")
        self.assertEqual(call["ExpectedBucketOwner"], self.args[3])
        self.assertEqual(call["ChecksumSHA256"], self.s3.head_object.return_value["ChecksumSHA256"])
        self.s3.put_object.side_effect = ClientError(412)
        self.assertFalse(upload(*self.args)["created"])
        self.s3.head_object.return_value["ChecksumSHA256"] = "corrupt"
        with self.assertRaisesRegex(RuntimeError, "no coincide"):
            upload(*self.args)

    def test_no_upload_if_content_or_owner_is_invalid(self):
        with self.assertRaises(ValueError):
            upload(b"bad", *self.args[1:])
        with self.assertRaises(ValueError):
            upload(*self.args[:3], "unknown", self.args[4])
        self.s3.put_object.assert_not_called()

    def test_access_denied_cannot_be_construed_as_success(self):
        self.s3.put_object.side_effect = ClientError(403)
        with self.assertRaisesRegex(RuntimeError, "S3"):
            upload(*self.args)
        self.s3.head_object.assert_not_called()
