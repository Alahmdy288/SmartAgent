"""Public HTTP transport with DNS validation AND connection to the resolved IP.

No environment proxies; TLS is verified for the original hostname. Recheck each
redirect and every resource independently. Deliberately reject non-web ports.
"""
from __future__ import annotations
import http.client, socket, ssl, ipaddress
from urllib.parse import urlsplit

def public_address(url):
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('الرابط غير صالح أو لا يستخدم HTTP/HTTPS')
    host=parsed.hostname.strip('.').lower().encode('idna').decode('ascii')
    port=parsed.port or (443 if parsed.scheme=='https' else 80)
    if port != (443 if parsed.scheme=='https' else 80):
        raise ValueError('منفذ الويب غير مسموح')
    if host=='localhost' or host.endswith(('.localhost','.local','.internal','.test')):
        raise ValueError('عناوين الشبكات الداخلية محظورة')
    records=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    if not records or any(not ipaddress.ip_address(row[4][0]).is_global or
                          ipaddress.ip_address(row[4][0]).is_multicast for row in records):
        raise ValueError('عنوان الشبكة غير عام')
    return parsed,host,port,records

def fetch(url,*,method='GET',headers=None,body=None,max_bytes=350000):
    if method not in ('GET','HEAD','POST','OPTIONS'):
        raise ValueError('طريقة HTTP غير مدعومة')
    if body is not None and len(body)>2*1024*1024:
        raise ValueError('طلب HTTP كبير')
    parsed,host,port,records=public_address(url)
    connection=http.client.HTTPConnection(host,port,timeout=12)
    # Resolve only once: connect directly to a validated sockaddr, without a
    # second resolver invocation. Keep the HTTP Host and TLS SNI original.
    def connect():
        last=None
        for af,kind,proto,_,address in records[:4]:
            sock=socket.socket(af,kind,proto)
            sock.settimeout(8)
            try:
                sock.connect(address)
                if parsed.scheme=='https':
                    sock=ssl.create_default_context().wrap_socket(sock,server_hostname=host)
                connection.sock=sock
                return
            except OSError as exc:
                sock.close();last=exc
        raise last or OSError('no permitted address')
    connection.connect=connect
    drop={'host','connection','proxy-connection','proxy-authorization','transfer-encoding',
          'content-length','accept-encoding','upgrade','te','trailer','keep-alive'}
    request_headers={k:v for k,v in (headers or {}).items() if k.lower() not in drop}
    request_headers['Accept-Encoding']='identity'
    request_headers.setdefault('User-Agent','SmartAgent/1.0 (public web)')
    try:
        target=parsed.path or '/'
        if parsed.query: target+='?'+parsed.query
        connection.request(method,target,body=body,headers=request_headers)
        res=connection.getresponse()
        data=res.read(max_bytes+1)
        if len(data)>max_bytes: raise ValueError('استجابة HTTP كبيرة')
        response_headers={k.lower():v for k,v in res.getheaders()}
        return res.status,response_headers,data
    finally:
        connection.close()
