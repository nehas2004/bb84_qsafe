import urllib.request
req = urllib.request.Request('http://127.0.0.1:5000/api/comparative/chart')
res = urllib.request.urlopen(req)
with open('test_chart.png', 'wb') as f:
    f.write(res.read())
