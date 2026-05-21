import urllib.request, json
data = json.dumps({'length': 200}).encode()
req = urllib.request.Request('http://127.0.0.1:5000/api/set_attack_mode', data=json.dumps({'mode': 'eavesdrop'}).encode(), headers={'Content-Type':'application/json'})
urllib.request.urlopen(req)

req = urllib.request.Request('http://127.0.0.1:5000/api/generate_keys', data=data, headers={'Content-Type':'application/json'})
urllib.request.urlopen(req)

req = urllib.request.Request('http://127.0.0.1:5000/api/bob_measure', data=json.dumps({}).encode(), headers={'Content-Type':'application/json'})
res = json.loads(urllib.request.urlopen(req).read())
bobBases = res['bobBases']
bobBits = res['measuredBits']

req = urllib.request.Request('http://127.0.0.1:5000/api/sift_keys', data=json.dumps({'bobBases': bobBases, 'bobBits': bobBits, 'aliceBases': None}).encode(), headers={'Content-Type':'application/json'})
res = json.loads(urllib.request.urlopen(req).read())
siftedKey = res['siftedKey']
matches = res['matches']

req = urllib.request.Request('http://127.0.0.1:5000/api/sample_key', data=json.dumps({'siftedKey': siftedKey}).encode(), headers={'Content-Type':'application/json'})
res = json.loads(urllib.request.urlopen(req).read())
sampleIndices = res['sampleIndices']
sampleBits = res['sampleBits']
remainingKey = res['remainingKey']

req = urllib.request.Request('http://127.0.0.1:5000/api/compare_sample', data=json.dumps({'sampleIndices': sampleIndices, 'bobSampleBits': sampleBits, 'bobRemainingKey': remainingKey, 'originalMatches': matches, 'noise_tolerance_enabled': True}).encode(), headers={'Content-Type':'application/json'})
res = json.loads(urllib.request.urlopen(req).read())
print(f"QBER: {res.get('qber')}, TRUE_QBER: {res.get('true_qber')}")
