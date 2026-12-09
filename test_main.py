import unittest
from unittest.mock import patch
from main import APIClient, origin, safe_url, field, benchmark

class Tests(unittest.TestCase):
    def test_origin(self):
        self.assertEqual(origin('https://example.com'), origin('https://example.com:443'))
    def test_downgrade(self):
        with self.assertRaises(ValueError):
            APIClient('https://example.com', token='secret').build_url('http://example.com/a')
    def test_cross_origin(self):
        with self.assertRaises(ValueError):
            APIClient('https://example.com').build_url('https://other.example/a')
    def test_redaction(self):
        self.assertNotIn('secret', safe_url('https://example.com/?token=secret'))
    def test_field(self):
        self.assertEqual(field({'a':[{'b':2}]}, 'a.0.b'), 2)
    def test_benchmark(self):
        self.assertEqual(benchmark([{'success':True,'elapsed_seconds':.1}])['benchmark']['p95_ms'],100)
    def test_redirect(self):
        import requests
        r=requests.Response(); r.status_code=302; r.url='https://example.com/a'; r._content=b''; r._content_consumed=True
        with patch.object(requests.Session,'request',return_value=r):
            self.assertFalse(APIClient('https://example.com').request('GET','a')['success'])

if __name__ == '__main__': unittest.main()
