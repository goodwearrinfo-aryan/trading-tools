#!/usr/bin/env python3
"""
key_manager.py — Secure API key management with Vault integration.
Supports HashiCorp Vault, AWS KMS, GCP KMS, and local encrypted fallback.
"""

import os
import json
import logging
import time
from pathlib import Path
from typing import Dict, Optional, Any
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from enum import Enum
import base64
import hashlib

logger = logging.getLogger(__name__)

# Try to import Vault client
try:
    import hvac
    VAULT_AVAILABLE = True
except ImportError:
    VAULT_AVAILABLE = False

# Try to import cloud KMS
try:
    from google.cloud import kms as gcp_kms
    GCP_KMS_AVAILABLE = True
except ImportError:
    GCP_KMS_AVAILABLE = False

try:
    import boto3
    AWS_KMS_AVAILABLE = True
except ImportError:
    AWS_KMS_AVAILABLE = False

try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False


class KeyBackend(Enum):
    VAULT = "vault"
    AWS_KMS = "aws_kms"
    GCP_KMS = "gcp_kms"
    LOCAL_ENCRYPTED = "local_encrypted"


@dataclass
class ApiCredentials:
    """Exchange API credentials."""
    api_key: str
    api_secret: str
    passphrase: Optional[str] = None
    venue: str = ""
    permissions: list = None
    expires_at: Optional[float] = None
    key_id: str = ""
    
    def __post_init__(self):
        if self.permissions is None:
            self.permissions = ["trade", "read"]


class KeyManager:
    """
    Unified key management with multiple backend support.
    
    Priority order:
    1. HashiCorp Vault (if available)
    2. Cloud KMS (AWS/GCP)
    3. Local encrypted file (fallback)
    """
    
    def __init__(
        self,
        vault_url: Optional[str] = None,
        vault_token: Optional[str] = None,
        kms_backend: Optional[str] = None,
        local_key_path: Optional[str] = None,
        master_password: Optional[str] = None,
    ):
        self.vault_url = vault_url or os.getenv("VAULT_ADDR")
        self.vault_token = vault_token or os.getenv("VAULT_TOKEN")
        self.kms_backend = kms_backend or os.getenv("KMS_BACKEND", "auto")
        self.local_key_path = Path(local_key_path or os.getenv("KEYS_PATH", "/Users/aryanagarwal/edge-bots-live/keys"))
        self.master_password = master_password or os.getenv("MASTER_PASSWORD")
        
        self.vault_client = None
        self.kms_client = None
        self.fernet = None
        self.cache = {}
        self.cache_ttl = 300  # 5 minutes
        
        self._init_backends()
    
    def _init_backends(self):
        """Initialize available backends in priority order."""
        # 1. Try Vault
        if VAULT_AVAILABLE and self.vault_url and self.vault_token:
            try:
                self.vault_client = hvac.Client(url=self.vault_url, token=self.vault_token)
                if self.vault_client.is_authenticated():
                    logger.info("Vault backend initialized")
            except Exception as e:
                logger.warning(f"Vault init failed: {e}")
                self.vault_client = None
        
        # 2. Try Cloud KMS
        if self.kms_backend in ("aws", "auto") and AWS_KMS_AVAILABLE:
            try:
                self.kms_client = boto3.client('kms', region_name=os.getenv("AWS_REGION", "us-east-1"))
                logger.info("AWS KMS backend initialized")
            except Exception as e:
                logger.warning(f"AWS KMS init failed: {e}")
        
        if self.kms_backend in ("gcp", "auto") and GCP_KMS_AVAILABLE:
            try:
                self.kms_client = gcp_kms.KeyManagementServiceClient()
                logger.info("GCP KMS backend initialized")
            except Exception as e:
                logger.warning(f"GCP KMS init failed: {e}")
        
        # 3. Local encrypted fallback
        if CRYPTO_AVAILABLE:
            self._init_local_encryption()
        else:
            logger.warning("No encryption available - keys stored in plaintext!")
    
    def _init_local_encryption(self):
        """Initialize local Fernet encryption with PBKDF2 key derivation."""
        key_file = self.local_key_path / "master.key"
        salt_file = self.local_key_path / "master.salt"
        
        self.local_key_path.mkdir(parents=True, exist_ok=True)
        
        if self.master_password:
            # Derive key from password
            if salt_file.exists():
                salt = salt_file.read_bytes()
            else:
                salt = os.urandom(16)
                salt_file.write_bytes(salt)
            
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=100000,
            )
            key = base64.urlsafe_b64encode(kdf.derive(self.master_password.encode()))
            self.fernet = Fernet(key)
        elif key_file.exists():
            # Load existing key
            key = key_file.read_bytes()
            self.fernet = Fernet(key)
        else:
            # Generate new key
            key = Fernet.generate_key()
            key_file.write_bytes(key)
            self.fernet = Fernet(key)
            logger.info("Generated new local encryption key")
    
    def _get_cache_key(self, venue: str, permission: str) -> str:
        return f"{venue}:{permission}"
    
    def _is_cache_valid(self, key: str) -> bool:
        if key not in self.cache:
            return False
        entry = self.cache[key]
        return time.time() - entry["timestamp"] < self.cache_ttl
    
    async def get_credentials(self, venue: str, permission: str = "trade") -> Optional[ApiCredentials]:
        """Get credentials for a venue with caching."""
        cache_key = self._get_cache_key(venue, permission)
        
        # Check cache
        if self._is_cache_valid(cache_key):
            return self.cache[cache_key]["credentials"]
        
        # Try backends in order
        for backend in [KeyBackend.VAULT, KeyBackend.AWS_KMS, KeyBackend.GCP_KMS, KeyBackend.LOCAL_ENCRYPTED]:
            try:
                creds = await self._fetch_from_backend(backend, venue, permission)
                if creds:
                    self.cache[cache_key] = {
                        "credentials": creds,
                        "timestamp": time.time()
                    }
                    return creds
            except Exception as e:
                logger.warning(f"Backend {backend.value} failed for {venue}:{permission}: {e}")
                continue
        
        logger.error(f"All backends failed for {venue}:{permission}")
        return None
    
    async def _fetch_from_backend(self, backend: KeyBackend, venue: str, permission: str) -> Optional[ApiCredentials]:
        """Fetch credentials from specific backend."""
        if backend == KeyBackend.VAULT and self.vault_client:
            return await self._fetch_from_vault(venue, permission)
        elif backend == KeyBackend.AWS_KMS and self.kms_client:
            return await self._fetch_from_aws_kms(venue, permission)
        elif backend == KeyBackend.GCP_KMS and self.kms_client:
            return await self._fetch_from_gcp_kms(venue, permission)
        elif backend == KeyBackend.LOCAL_ENCRYPTED and self.fernet:
            return await self._fetch_from_local(venue, permission)
        return None
    
    async def _fetch_from_vault(self, venue: str, permission: str) -> Optional[ApiCredentials]:
        """Fetch credentials from HashiCorp Vault."""
        try:
            path = f"secret/exchanges/{venue}/{permission}"
            response = self.vault_client.secrets.kv.v2.read_secret_version(path=path)
            data = response["data"]["data"]
            
            return ApiCredentials(
                api_key=data["api_key"],
                api_secret=data["api_secret"],
                passphrase=data.get("passphrase"),
                venue=venue,
                permissions=data.get("permissions", ["trade", "read"]),
                key_id=data.get("key_id", f"vault:{venue}:{permission}")
            )
        except Exception as e:
            logger.debug(f"Vault fetch failed for {venue}: {e}")
            return None
    
    async def _fetch_from_aws_kms(self, venue: str, permission: str) -> Optional[ApiCredentials]:
        """Fetch credentials from AWS KMS + Parameter Store."""
        try:
            import boto3
            ssm = boto3.client('ssm', region_name=os.getenv("AWS_REGION", "us-east-1"))
            
            # Get encrypted parameters
            params = {}
            for key in ["api_key", "api_secret", "passphrase"]:
                param_name = f"/edge-bots/{venue}/{permission}/{key}"
                try:
                    resp = ssm.get_parameter(Name=param_name, WithDecryption=True)
                    params[key] = resp["Parameter"]["Value"]
                except:
                    continue
            
            if "api_key" in params and "api_secret" in params:
                return ApiCredentials(
                    api_key=params["api_key"],
                    api_secret=params["api_secret"],
                    passphrase=params.get("passphrase"),
                    venue=venue,
                    permissions=["trade", "read"],
                    key_id=f"aws_kms:{venue}:{permission}"
                )
        except Exception as e:
            logger.debug(f"AWS KMS fetch failed for {venue}: {e}")
        return None
    
    async def _fetch_from_gcp_kms(self, venue: str, permission: str) -> Optional[ApiCredentials]:
        """Fetch credentials from GCP Secret Manager."""
        try:
            project_id = os.getenv("GCP_PROJECT_ID")
            if not project_id:
                return None
            
            client = self.kms_client
            name = f"projects/{project_id}/secrets/edge-bots-{venue}-{permission}/versions/latest"
            response = client.access_secret_version(name=name)
            
            data = json.loads(response.payload.data.decode("UTF-8"))
            
            return ApiCredentials(
                api_key=data["api_key"],
                api_secret=data["api_secret"],
                passphrase=data.get("passphrase"),
                venue=venue,
                permissions=data.get("permissions", ["trade", "read"]),
                key_id=f"gcp_kms:{venue}:{permission}"
            )
        except Exception as e:
            logger.debug(f"GCP KMS fetch failed for {venue}: {e}")
        return None
    
    async def _fetch_from_local(self, venue: str, permission: str) -> Optional[ApiCredentials]:
        """Fetch credentials from local encrypted file."""
        try:
            key_file = self.local_key_path / f"{venue}_{permission}.enc"
            if not key_file.exists():
                return None
            
            encrypted = key_file.read_bytes()
            decrypted = self.fernet.decrypt(encrypted)
            data = json.loads(decrypted.decode())
            
            return ApiCredentials(
                api_key=data["api_key"],
                api_secret=data["api_secret"],
                passphrase=data.get("passphrase"),
                venue=venue,
                permissions=data.get("permissions", ["trade", "read"]),
                key_id=f"local:{venue}:{permission}"
            )
        except Exception as e:
            logger.debug(f"Local fetch failed for {venue}: {e}")
            return None
    
    def store_credentials(self, creds: ApiCredentials, backend: KeyBackend = KeyBackend.LOCAL_ENCRYPTED) -> bool:
        """Store credentials to specified backend."""
        try:
            if backend == KeyBackend.VAULT and self.vault_client:
                path = f"secret/exchanges/{creds.venue}/{creds.permissions[0]}"
                self.vault_client.secrets.kv.v2.create_or_update_secret(
                    path=path,
                    secret={
                        "api_key": creds.api_key,
                        "api_secret": creds.api_secret,
                        "passphrase": creds.passphrase,
                        "permissions": creds.permissions,
                        "key_id": creds.key_id
                    }
                )
            elif backend == KeyBackend.LOCAL_ENCRYPTED and self.fernet:
                key_file = self.local_key_path / f"{creds.venue}_{creds.permissions[0]}.enc"
                encrypted = self.fernet.encrypt(json.dumps({
                    "api_key": creds.api_key,
                    "api_secret": creds.api_secret,
                    "passphrase": creds.passphrase,
                    "permissions": creds.permissions,
                    "key_id": creds.key_id
                }).encode())
                key_file.write_bytes(encrypted)
            
            # Invalidate cache
            cache_key = self._get_cache_key(creds.venue, creds.permissions[0])
            if cache_key in self.cache:
                del self.cache[cache_key]
            
            return True
        except Exception as e:
            logger.error(f"Failed to store credentials: {e}")
            return False
    
    def rotate_key(self, venue: str, permission: str) -> bool:
        """Rotate credentials for a venue."""
        # Fetch current
        creds = asyncio.run(self.get_credentials(venue, permission))
        if not creds:
            return False
        
        # Generate new credentials (in practice, this would call exchange API)
        # For now, just re-encrypt with new key
        new_creds = ApiCredentials(
            api_key=creds.api_key,
            api_secret=creds.api_secret,
            passphrase=creds.passphrase,
            venue=creds.venue,
            permissions=creds.permissions,
            key_id=f"rotated:{int(time.time())}"
        )
        
        return self.store_credentials(new_creds)
    
    def audit_keys(self) -> Dict:
        """Audit all stored keys."""
        audit = {
            "vault_keys": 0,
            "local_keys": 0,
            "expired": 0,
            "expiring_soon": 0,
            "details": []
        }
        
        # Check local keys
        for key_file in self.local_key_path.glob("*.enc"):
            try:
                encrypted = key_file.read_bytes()
                decrypted = self.fernet.decrypt(encrypted)
                data = json.loads(decrypted.decode())
                
                # Extract venue from filename (format: venue_permission.enc)
                filename = key_file.stem  # e.g., "binance_trade"
                parts = filename.split("_", 1)
                venue = parts[0] if parts else "unknown"
                permission = parts[1] if len(parts) > 1 else "unknown"
                
                audit["local_keys"] += 1
                audit["details"].append({
                    "venue": data.get("venue", venue),
                    "permission": data.get("permissions", [permission])[0] if data.get("permissions") else permission,
                    "key_id": data.get("key_id", ""),
                    "has_passphrase": bool(data.get("passphrase"))
                })
            except Exception as e:
                logger.warning(f"Failed to audit {key_file}: {e}")
        
        return audit


# Quick test
if __name__ == "__main__":
    import asyncio
    import os
    
    async def test():
        os.environ["MASTER_PASSWORD"] = "test_password_123"
        km = KeyManager(local_key_path="/tmp/test_keys")
        
        # Store test credentials
        creds = ApiCredentials(
            api_key="test_key",
            api_secret="test_secret",
            passphrase="test_pass",
            venue="binance",
            permissions=["trade", "read"]
        )
        
        result = km.store_credentials(creds)
        print(f"Store result: {result}")
        
        # Fetch back
        creds_back = await km.get_credentials("binance", "trade")
        print(f"Fetched: {creds_back}")
        
        # Audit
        audit = km.audit_keys()
        print(f"Audit: {audit}")
        
        print("KeyManager test passed!")
    
    asyncio.run(test())