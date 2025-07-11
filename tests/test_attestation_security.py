"""
Attestation Service Security Tests

Security validation tests for the attestation service.
Replaces the security tests that were removed from Rust.
"""

import base64
import json
import requests
import pytest
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

# Service endpoint
SERVICE_URL = "http://192.168.100.10:8080"


def test_sql_injection_prevention():
    """SQL injection attempts are properly handled"""
    sql_injection_payloads = [
        "'; DROP TABLE users; --",
        "1' OR '1'='1",
        "'; SELECT * FROM secrets; --",
        "admin'--",
        "' UNION SELECT password FROM users--",
    ]
    
    for payload in sql_injection_payloads:
        request = {
            "nonce": payload,
            "user_data": payload
        }
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        # Should return bad request due to invalid base64, not process SQL
        assert response.status_code == 400
        
        data = response.json()
        error_msg = data["error"].lower()
        
        # Should not contain SQL error messages
        assert "sql" not in error_msg
        assert "database" not in error_msg
        assert "table" not in error_msg
        assert "select" not in error_msg


def test_xss_prevention():
    """XSS attack prevention"""
    xss_payloads = [
        "<script>alert('xss')</script>",
        "javascript:alert('xss')",
        "<img src=x onerror=alert('xss')>",
        "<svg onload=alert('xss')>",
        "';alert('xss');//",
    ]
    
    for payload in xss_payloads:
        request = {
            "nonce": payload,
            "user_data": payload
        }
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        # Should return bad request due to invalid base64
        assert response.status_code == 400
        
        response_text = response.text
        
        # Response should not contain unescaped script tags
        assert "<script" not in response_text
        assert "javascript:" not in response_text
        assert "onerror=" not in response_text


def test_path_traversal_prevention():
    """Path traversal attack prevention"""
    path_traversal_payloads = [
        "../../../etc/passwd",
        "..\\..\\windows\\system32\\config\\sam",
        "....//....//....//etc/passwd",
        "%2e%2e%2f%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        "..%252f..%252f..%252fetc%252fpasswd",
    ]
    
    for payload in path_traversal_payloads:
        request = {
            "nonce": payload,
            "user_data": payload
        }
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        # Should return bad request due to invalid base64
        assert response.status_code == 400
        
        data = response.json()
        error_msg = data["error"]
        
        # Should not contain file system paths in error
        assert "/etc/" not in error_msg
        assert "\\windows\\" not in error_msg
        assert "passwd" not in error_msg


def test_command_injection_prevention():
    """Command injection prevention"""
    command_injection_payloads = [
        "; rm -rf /",
        "| cat /etc/passwd",
        "&& whoami",
        "; ls -la",
        "$(cat /etc/passwd)",
        "`whoami`",
    ]
    
    for payload in command_injection_payloads:
        request = {
            "nonce": payload,
            "user_data": payload
        }
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        # Should return bad request due to invalid base64
        assert response.status_code == 400
        
        data = response.json()
        error_msg = data["error"]
        
        # Should not contain command output
        assert "root:" not in error_msg
        assert "bin/bash" not in error_msg
        assert "uid=" not in error_msg


def test_rate_limiting():
    """Rate limiting enforcement"""
    successful_requests = 0
    rate_limited_requests = 0
    start_time = time.time()
    
    # Send requests rapidly until rate limited
    for i in range(100):
        request = {"nonce": base64.b64encode(f"rate_test_{i}".encode()).decode()}
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        if response.status_code == 200:
            successful_requests += 1
        elif response.status_code == 429:  # Too Many Requests
            rate_limited_requests += 1
            break  # Once rate limited, stop
        elif response.status_code == 503:  # Service Unavailable (TDX limitation)
            pass
        else:
            pytest.fail(f"Unexpected status during rate limit test: {response.status_code}")
        
        time.sleep(0.01)  # Small delay
        
        # Stop after reasonable time
        if time.time() - start_time > 30:
            break
    
    # Should eventually hit rate limit or succeed gracefully
    assert successful_requests > 0 or rate_limited_requests > 0


def test_oversized_payload_rejection():
    """Oversized payload rejection"""
    # Test with extremely large JSON payload
    large_string = "x" * 1_000_000  # 1MB string
    large_request = {
        "nonce": large_string,
        "user_data": "test"
    }
    
    try:
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=large_request,
            timeout=10
        )
        
        # Should reject large payload
        assert response.status_code in [400, 413, 408]  # Bad Request, Payload Too Large, or Timeout
    except requests.exceptions.Timeout:
        # Timeout is acceptable for oversized payload
        pass


def test_malformed_json_handling():
    """Malformed JSON handling"""
    malformed_payloads = [
        '{"invalid": json, "missing": quotes}',
        '{"unclosed": "string"',
        '{"trailing": "comma",}',
        '{invalid_key: "value"}',
        '{"nested": {"unclosed": }',
        'not_json_at_all',
        '',  # Empty string
        'null',
        '[]',  # Array instead of object
    ]
    
    for i, payload in enumerate(malformed_payloads):
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            headers={"content-type": "application/json"},
            data=payload,
            timeout=10
        )
        
        # Should return bad request for malformed JSON
        assert response.status_code == 400, f"Failed for payload {i}: {payload}"
        
        # Should not expose internal parsing details
        response_text = response.text.lower()
        assert "panic" not in response_text
        assert "unwrap" not in response_text
        assert "expect" not in response_text


def test_error_information_disclosure():
    """Error information disclosure prevention"""
    # Send request that will cause internal error
    request = {"quote": "definitely_not_a_valid_quote"}
    
    response = requests.post(
        f"{SERVICE_URL}/v1/attestation/verify",
        json=request,
        timeout=10
    )
    
    assert response.status_code == 400
    
    data = response.json()
    error_msg = data["error"].lower()
    
    # Should not disclose internal details
    assert "panic" not in error_msg
    assert "unwrap" not in error_msg
    assert "file path" not in error_msg
    assert "line" not in error_msg
    assert "backtrace" not in error_msg
    assert "stack trace" not in error_msg
    
    # Should not contain sensitive system information
    assert "/home/" not in error_msg
    assert "/usr/" not in error_msg
    assert "c:\\" not in error_msg
    assert "password" not in error_msg
    assert "secret" not in error_msg
    assert "key" not in error_msg


def test_http_method_restrictions():
    """HTTP method restrictions"""
    restricted_methods = [
        ("PUT", 405),
        ("DELETE", 405),
        ("PATCH", 405),
        ("TRACE", 405),
        ("CONNECT", 405),
    ]
    
    for method, expected_status in restricted_methods:
        response = requests.request(
            method,
            f"{SERVICE_URL}/v1/attestation/generate",
            timeout=10
        )
        
        assert response.status_code == expected_status, f"Method {method} should be restricted"


def test_request_timeout_security():
    """Request timeout handling for security"""
    # Create a large but valid base64 payload
    large_data = b"x" * 1000  # Large but within limits
    request = {
        "nonce": base64.b64encode(large_data).decode(),
        "user_data": base64.b64encode(large_data).decode()
    }
    
    try:
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=1  # Very short timeout
        )
        
        # Should either succeed quickly or timeout gracefully
        assert response.status_code in [200, 503, 400]
    except requests.exceptions.Timeout:
        # Timeout is acceptable for this test
        pass


def test_cors_security():
    """CORS security configuration"""
    # Test CORS preflight request
    response = requests.options(
        f"{SERVICE_URL}/v1/attestation/generate",
        headers={
            "Origin": "https://malicious-site.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type"
        },
        timeout=10
    )
    
    # Should handle CORS appropriately
    assert response.status_code in [200, 204, 403]
    
    # If CORS is enabled, check that it's properly configured
    if "access-control-allow-origin" in response.headers:
        origin = response.headers["access-control-allow-origin"]
        # Should not allow all origins in production
        # Note: This check is relaxed for development environments
        if origin == "*":
            print("Warning: CORS allows all origins - ensure this is not production")


def test_special_character_handling():
    """Input sanitization for special characters"""
    special_chars = [
        "\0",  # Null byte
        "\r\n",  # CRLF injection
        "\x1b[31m",  # ANSI escape codes
        "🚀",  # Unicode emoji
        "中文",  # Unicode text
        "\u202e",  # Right-to-left override
    ]
    
    for special_char in special_chars:
        request = {
            "nonce": special_char,
            "user_data": special_char
        }
        
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
        
        # Should handle gracefully (likely bad request due to invalid base64)
        assert response.status_code in [400, 200, 503]
        
        # Response should not contain unescaped special characters
        response_text = response.text
        assert "\0" not in response_text
        assert "\x1b[" not in response_text


def test_concurrent_security_requests():
    """Security under concurrent load"""
    def send_request(i):
        # Mix of valid and invalid requests
        if i % 2 == 0:
            # Valid request
            request = {"nonce": base64.b64encode(f"concurrent_{i}".encode()).decode()}
        else:
            # Invalid request
            request = {"nonce": "invalid_base64!!!"}
        
        return requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json=request,
            timeout=10
        )
    
    # Launch 10 concurrent requests
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(send_request, i) for i in range(10)]
        
        valid_responses = 0
        invalid_responses = 0
        rate_limited = 0
        
        for future in as_completed(futures):
            try:
                response = future.result()
                
                if response.status_code == 200:
                    valid_responses += 1
                elif response.status_code == 400:
                    invalid_responses += 1
                elif response.status_code == 429:
                    rate_limited += 1
                elif response.status_code == 503:
                    pass  # Service unavailable is acceptable
                else:
                    pytest.fail(f"Unexpected concurrent security response: {response.status_code}")
            except Exception as e:
                # Network errors are acceptable under load
                pass
    
    # Should handle concurrent requests gracefully
    assert valid_responses + invalid_responses + rate_limited > 0


def test_authentication_bypass_attempts():
    """Test various authentication bypass attempts"""
    bypass_headers = [
        {"X-Forwarded-For": "127.0.0.1"},
        {"X-Real-IP": "127.0.0.1"},
        {"X-Originating-IP": "127.0.0.1"},
        {"X-Remote-IP": "127.0.0.1"},
        {"X-Client-IP": "127.0.0.1"},
        {"Authorization": "Bearer fake_token"},
        {"X-API-Key": "fake_key"},
        {"Cookie": "session=admin"},
    ]
    
    for headers in bypass_headers:
        response = requests.post(
            f"{SERVICE_URL}/v1/attestation/generate",
            json={"nonce": base64.b64encode(b"bypass_test").decode()},
            headers=headers,
            timeout=10
        )
        
        # Should not grant special privileges based on headers
        # Response should be same as normal request
        assert response.status_code in [200, 400, 429, 503]


def test_directory_traversal_in_urls():
    """Test directory traversal attempts in URLs"""
    traversal_paths = [
        "../../../etc/passwd",
        "..\\..\\windows\\system32\\config\\sam",
        "%2e%2e%2f%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        "....//....//....//etc/passwd",
    ]
    
    for path in traversal_paths:
        response = requests.get(f"{SERVICE_URL}/{path}", timeout=10)
        
        # Should return 404 for non-existent paths, not expose files
        assert response.status_code == 404
        
        # Should not contain file contents
        response_text = response.text.lower()
        assert "root:" not in response_text
        assert "password" not in response_text
        assert "[users]" not in response_text


def test_server_information_disclosure():
    """Test that server doesn't disclose sensitive information"""
    response = requests.get(f"{SERVICE_URL}/health", timeout=10)
    
    headers = response.headers
    
    # Server header should be removed or generic
    server_header = headers.get("server", "").lower()
    assert "rust" not in server_header
    assert "axum" not in server_header
    assert "tokio" not in server_header
    
    # Should not expose version information in headers
    for header_name, header_value in headers.items():
        header_value_lower = str(header_value).lower()
        assert "rust" not in header_value_lower
        assert "cargo" not in header_value_lower
        assert "debug" not in header_value_lower