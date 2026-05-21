#!/usr/bin/env python3
"""
Test script to verify the WiFi decryption fix.

This simulates the distributed scenario where:
1. Alice generates quantum keys and syncs to Bob
2. Alice sends encrypted messages to Bob
3. Bob receives and decrypts messages successfully (without "decryption failed")

Steps:
1. Clear previous state
2. Alice: Generate quantum key and sync to Bob
3. Alice: Send a message (this uses the chat/send endpoint)
4. Bob simulation: /api/chat/receive is called to receive the message
5. Bob: Fetch messages and verify decryption works
"""

import requests
import json
import time

BASE_URL = 'http://localhost:5000'

def test_wifi_decryption_scenario():
    print("=" * 70)
    print("TESTING WiFi DISTRIBUTED SCENARIO - Decryption Fix Verification")
    print("=" * 70)
    
    # Step 0: Clear state
    print("\n[STEP 0] Clearing previous chat state...")
    requests.post(f'{BASE_URL}/api/chat/clear')
    print("✓ Chat cleared")
    
    # Step 1: Simulate Alice generating quantum key locally  
    print("\n[STEP 1] Alice: Generating quantum key (40 bits)...")
    r = requests.post(f'{BASE_URL}/api/qkd/quick_generate', json={'length': 40})
    if r.status_code != 200:
        print(f"✗ FAILED: {r.json()}")
        return False
    data = r.json()
    shared_key = data.get('shared_key', '')
    qber = data.get('qber', 0)
    print(f"✓ Key generated: {len(shared_key)} bits | QBER: {qber}%")
    
    # Step 2: Simulate Alice syncing key to Bob over WiFi
    # This is what happens when Bob calls /api/qkd/sync_key with the key from Alice
    print("\n[STEP 2] Alice→Bob: Syncing quantum key over WiFi...")
    r = requests.post(f'{BASE_URL}/api/qkd/sync_key', json={'shared_key': shared_key})
    if r.status_code != 200:
        print(f"✗ FAILED to sync key: {r.json()}")
        return False
    print(f"✓ Key synced to Bob: {r.json()}")
    
    # Step 3: Alice sends first message
    print("\n[STEP 3] Alice: Sending message #1...")
    message1 = "Hello Bob! This is Alice."
    r = requests.post(f'{BASE_URL}/api/chat/send', 
                      json={'message': message1, 'sender': 'alice'})
    if r.status_code != 200:
        print(f"✗ FAILED to send message: {r.json()}")
        return False
    entry1 = r.json().get('entry', {})
    bits_remaining_1 = r.json().get('bits_remaining', 0)
    enc_hex_1 = entry1.get('encrypted_hex', '')
    print(f"✓ Message sent | Encrypted: {enc_hex_1[:20]}... | Bits remaining: {bits_remaining_1}")
    
    # Step 4: Alice sends second message
    print("\n[STEP 4] Alice: Sending message #2...")
    message2 = "The quantum key is working!"
    r = requests.post(f'{BASE_URL}/api/chat/send',
                      json={'message': message2, 'sender': 'alice'})
    if r.status_code != 200:
        print(f"✗ FAILED to send message: {r.json()}")
        return False
    entry2 = r.json().get('entry', {})
    bits_remaining_2 = r.json().get('bits_remaining', 0)
    enc_hex_2 = entry2.get('encrypted_hex', '')
    print(f"✓ Message sent | Encrypted: {enc_hex_2[:20]}... | Bits remaining: {bits_remaining_2}")
    
    # Step 5: Simulate network delivery - Bob receives messages
    print("\n[STEP 5] Bob: Receiving messages from Alice (via /api/chat/receive)...")
    
    # Remove key_used to simulate network sent message (WiFi scenario)
    peer_entry1 = dict(entry1)
    peer_entry1['key_used'] = ''  # Strip the key for WiFi transmission
    peer_entry1['plaintext'] = ''
    
    r = requests.post(f'{BASE_URL}/api/chat/receive', json=peer_entry1)
    if r.status_code != 200:
        print(f"✗ FAILED to receive message 1: {r.json()}")
        return False
    print(f"✓ Message 1 received by Bob")
    
    peer_entry2 = dict(entry2)
    peer_entry2['key_used'] = ''
    peer_entry2['plaintext'] = ''
    
    r = requests.post(f'{BASE_URL}/api/chat/receive', json=peer_entry2)
    if r.status_code != 200:
        print(f"✗ FAILED to receive message 2: {r.json()}")
        return False
    print(f"✓ Message 2 received by Bob")
    
    # Step 6: Bob fetches and decrypts messages
    print("\n[STEP 6] Bob: Fetching and decrypting messages...")
    r = requests.post(f'{BASE_URL}/api/chat/messages', json={})
    if r.status_code != 200:
        print(f"✗ FAILED to fetch messages: {r.json()}")
        return False
    
    messages = r.json().get('messages', [])
    print(f"✓ Fetched {len(messages)} messages")
    
    # Step 7: Verify decryption
    print("\n[STEP 7] Bob: Verifying message decryption (KEY FIX VALIDATION)...")
    success = True
    for i, msg in enumerate(messages):
        sender = msg.get('sender', 'unknown')
        plaintext = msg.get('plaintext', '')
        encrypted_hex = msg.get('encrypted_hex', '')
        
        print(f"\n  Message {i+1}:")
        print(f"    From: {sender}")
        print(f"    Encrypted: {encrypted_hex[:20]}...")
        print(f"    Decrypted: \"{plaintext}\"")
        
        # Check if decryption failed
        if plaintext == "<decryption failed>":
            print(f"    ✗ DECRYPTION FAILED - THE FIX IS NOT WORKING!")
            success = False
        elif plaintext:
            print(f"    ✓ Successfully decrypted!")
        else:
            print(f"    ? No plaintext")
    
    # Step 8: Final validation
    print("\n" + "=" * 70)
    if success:
        print("✓ SUCCESS - WiFi distributed decryption is working correctly!")
        print(f"✓ Message 1 decrypted: \"{messages[0].get('plaintext', '')}\"")
        print(f"✓ Message 2 decrypted: \"{messages[1].get('plaintext', '')}\"")
        return True
    else:
        print("✗ FAILURE - Decryption is still failing!")
        print("✗ The fix may not be applied correctly or there are other issues.")
        return False

if __name__ == "__main__":
    try:
        success = test_wifi_decryption_scenario()
        if success:
            print("\n[RESULT] All tests PASSED - WiFi scenario works!")
            exit(0)
        else:
            print("\n[RESULT] Tests FAILED - WiFi scenario has issues!")
            exit(1)
    except Exception as e:
        print(f"\n[ERROR] Test failed with exception: {e}")
        import traceback
        traceback.print_exc()
        exit(1)
