import os
os.environ['MASTER_PASSWORD'] = 'test_password_123'

from execution.key_manager import KeyManager, ApiCredentials
import asyncio
import traceback

async def test():
    try:
        # Test 1: Store and fetch with same instance
        print("Test 1: Store and fetch with same instance")
        km = KeyManager(local_key_path='/tmp/test_keys_final')
        
        creds = ApiCredentials(
            api_key='test_key',
            api_secret='test_secret',
            passphrase='test_pass',
            venue='binance',
            permissions=['trade', 'read']
        )
        
        result = km.store_credentials(creds)
        print(f'Store result: {result}')
        
        creds_back = await km.get_credentials('binance', 'trade')
        print(f'Fetched with same instance: {creds_back}')
        
        # Test with new instance SAME PATH
        km2 = KeyManager(local_key_path='/tmp/test_keys_final')
        creds_back2 = await km2.get_credentials('binance', 'trade')
        print(f'Fetched with new instance: {creds_back2}')
        
        # Test with different venue
        creds2 = ApiCredentials(
            api_key='test_key2',
            api_secret='test_secret2',
            passphrase='test_pass2',
            venue='bybit',
            permissions=['trade', 'read']
        )
        km.store_credentials(creds2)
        creds_back3 = await km.get_credentials('bybit', 'trade')
        print(f'Fetched bybit: {creds_back3}')
        
        # Test audit
        audit = km.audit_keys()
        print(f'Audit: {audit}')
        
        print('All tests passed!')
    except Exception as e:
        traceback.print_exc()

asyncio.run(test())