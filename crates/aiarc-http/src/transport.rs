use reqwest::blocking::{Client, ClientBuilder};
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use reqwest::header::{
    ACCEPT_ENCODING, CONTENT_ENCODING, CONTENT_LENGTH, CONTENT_RANGE, ETAG, HeaderMap, HeaderName,
    HeaderValue, IF_MATCH, RANGE, TRANSFER_ENCODING,
};
use reqwest::{StatusCode, Url};
use std::io::{self, ErrorKind, Read};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::OnceCell;

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, message)
}

fn denied(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::PermissionDenied, message)
}

// Restrict IPv6 to global unicast. Exclude special-use and transition prefixes
// even when individual service addresses within them may be globally reachable.
// Prefix assignments: IANA IPv4 and IPv6 Special-Purpose Address Registries.
fn public_address(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => {
            !v4.is_private()
                && !v4.is_link_local()
                && !v4.is_documentation()
                && !matches!(
                    v4.octets(),
                    [0 | 127 | 224..=255, ..]
                        | [100, 64..=127, ..]
                        | [192, 0, 0, _]
                        | [192, 88, 99, _]
                        | [198, 18..=19, ..]
                )
        }
        IpAddr::V6(v6) => {
            matches!(v6.segments()[0], 0x2000..=0x3fff)
                && !matches!(
                    v6.segments(),
                    [0x2001, 0x0000..=0x01ff | 0x0db8, ..]
                        | [0x2002, ..]
                        | [0x3fff, 0x0000..=0x0fff, ..]
                )
        }
    }
}

struct PinnedResolver {
    host: String,
    addresses: Arc<OnceCell<Vec<SocketAddr>>>,
}

impl Resolve for PinnedResolver {
    fn resolve(&self, name: Name) -> Resolving {
        if !name.as_str().eq_ignore_ascii_case(&self.host) {
            return Box::pin(async { Err(denied("unapproved DNS name").into()) });
        }
        let cache = Arc::clone(&self.addresses);
        let host = self.host.clone();
        Box::pin(async move {
            let addresses = cache
                .get_or_try_init(|| async {
                    // An absolute name avoids implicit OS search-domain suffixes.
                    let absolute = format!("{}.", host.trim_end_matches('.'));
                    let mut addresses = Vec::new();
                    for addr in tokio::net::lookup_host((absolute.as_str(), 0)).await? {
                        if !public_address(addr.ip()) {
                            return Err(denied("DNS resolved to a restricted address"));
                        }
                        if !addresses.contains(&addr) {
                            if addresses.len() == 64 {
                                return Err(invalid("too many DNS addresses"));
                            }
                            addresses.push(addr);
                        }
                    }
                    if addresses.is_empty() {
                        return Err(io::Error::new(ErrorKind::NotFound, "no DNS addresses"));
                    }
                    Ok(addresses)
                })
                .await?;
            Ok(Box::new(addresses.clone().into_iter()) as Addrs)
        })
    }
}

pub(crate) struct Identity {
    pub(crate) len: u64,
    tag: HeaderValue,
}

pub(crate) struct Transport {
    client: Client,
    url: Url,
    timeout: Duration,
}

impl Transport {
    pub(crate) fn new(
        input: &str,
        allow_loopback: bool,
        allowed_hosts: &[String],
        timeout: Duration,
    ) -> io::Result<Self> {
        Self::with_client(
            Client::builder(),
            input,
            allow_loopback,
            allowed_hosts,
            timeout,
        )
    }

    fn with_client(
        builder: ClientBuilder,
        input: &str,
        allow_loopback: bool,
        allowed_hosts: &[String],
        timeout: Duration,
    ) -> io::Result<Self> {
        if input.len() > 16 * 1024 || input.bytes().any(|b| b.is_ascii_control()) {
            return Err(invalid("invalid remote URL"));
        }
        let url = Url::parse(input).map_err(|_| invalid("invalid remote URL"))?;
        if !url.username().is_empty() || url.password().is_some() || url.fragment().is_some() {
            return Err(denied("URL user information and fragments are forbidden"));
        }
        let host = url.host_str().ok_or_else(|| invalid("missing URL host"))?;
        // URL's WHATWG parser has already canonicalized IPv4 and DNS names.
        let host = host
            .strip_prefix('[')
            .and_then(|s| s.strip_suffix(']'))
            .unwrap_or(host);
        if !allowed_hosts.is_empty() && !allowed_hosts.iter().any(|h| h.eq_ignore_ascii_case(host))
        {
            return Err(denied("remote host is outside the allowlist"));
        }
        let ip = host.parse::<IpAddr>().ok();
        let local = allow_loopback
            && matches!(
                ip,
                Some(IpAddr::V4(Ipv4Addr::LOCALHOST) | IpAddr::V6(Ipv6Addr::LOCALHOST))
            );
        if ip.is_some_and(|ip| !public_address(ip) && !local) {
            return Err(denied("restricted remote address"));
        }
        if !(url.scheme() == "https" || local && url.scheme() == "http") {
            return Err(denied("HTTPS is required for this remote address"));
        }
        let client = builder
            .dns_resolver(Arc::new(PinnedResolver {
                host: host.to_owned(),
                addresses: Arc::new(OnceCell::new()),
            }))
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .retry(reqwest::retry::never())
            .referer(false)
            .no_gzip()
            .no_brotli()
            .no_deflate()
            .no_zstd()
            .timeout(timeout)
            .connect_timeout(timeout)
            .pool_max_idle_per_host(1)
            .build()
            .map_err(|_| io::Error::other("cannot initialize HTTP client"))?;
        Ok(Self {
            client,
            url,
            timeout,
        })
    }

    pub(crate) fn probe(&self, received: &mut u64) -> io::Result<Identity> {
        self.range(None, 0, &mut [0u8; 1], received)
    }

    pub(crate) fn fetch(
        &self,
        id: &Identity,
        offset: u64,
        buf: &mut [u8],
        received: &mut u64,
    ) -> io::Result<()> {
        self.range(Some(id), offset, buf, received).map(|_| ())
    }

    fn range(
        &self,
        identity: Option<&Identity>,
        offset: u64,
        buf: &mut [u8],
        received: &mut u64,
    ) -> io::Result<Identity> {
        let end = (buf.len() as u64)
            .checked_sub(1)
            .and_then(|n| offset.checked_add(n))
            .ok_or_else(|| invalid("invalid remote read range"))?;
        if identity.is_some_and(|id| end >= id.len) {
            return Err(invalid("remote range exceeds object length"));
        }
        let mut request = self
            .client
            .get(self.url.clone())
            .timeout(self.timeout)
            .header(ACCEPT_ENCODING, "identity")
            .header(RANGE, format!("bytes={offset}-{end}"));
        if let Some(id) = identity {
            request = request.header(IF_MATCH, &id.tag);
        }
        // Never propagate a reqwest error to callers. It may contain a signed URL.
        let mut response = request.send().map_err(|e| {
            if e.is_timeout() {
                io::Error::new(ErrorKind::TimedOut, "remote request timed out")
            } else {
                io::Error::other("cannot complete remote request")
            }
        })?;
        match response.status() {
            StatusCode::PARTIAL_CONTENT => (),
            StatusCode::PRECONDITION_FAILED => {
                return Err(invalid("opened remote archive has changed"));
            }
            StatusCode::BAD_GATEWAY
            | StatusCode::SERVICE_UNAVAILABLE
            | StatusCode::GATEWAY_TIMEOUT => {
                return Err(io::Error::new(
                    ErrorKind::WouldBlock,
                    "remote service temporarily unavailable",
                ));
            }
            _ => return Err(invalid("expected HTTP 206 Partial Content")),
        }
        let headers = response.headers();
        if headers.contains_key(TRANSFER_ENCODING)
            || single(headers, CONTENT_ENCODING)?
                .is_some_and(|v| !v.as_bytes().eq_ignore_ascii_case(b"identity"))
        {
            return Err(invalid("unsupported remote response encoding"));
        }
        let length = single(headers, CONTENT_LENGTH)?
            .and_then(|h| h.to_str().ok())
            .and_then(decimal);
        if length != Some(buf.len() as u64) {
            return Err(invalid("incorrect remote response length"));
        }
        let (first, last, total) = single(headers, CONTENT_RANGE)?
            .and_then(|h| h.to_str().ok())
            .and_then(content_range)
            .ok_or_else(|| invalid("invalid Content-Range"))?;
        if first != offset || last != end || end >= total {
            return Err(invalid("unexpected Content-Range"));
        }
        let tag = single(headers, ETAG)?
            .filter(|h| strong_tag(h.as_bytes()))
            .ok_or_else(|| invalid("a strong ETag is required"))?;
        if identity.is_some_and(|id| id.len != total || id.tag != *tag) {
            return Err(invalid("opened remote archive has changed"));
        }
        let id = Identity {
            len: total,
            tag: tag.clone(),
        };
        let mut remaining = buf;
        while !remaining.is_empty() {
            let n = response
                .read(remaining)
                .map_err(|_| invalid("incomplete remote response"))?;
            if n == 0 {
                return Err(invalid("incomplete remote response"));
            }
            *received += n as u64;
            remaining = &mut remaining[n..];
        }
        Ok(id)
    }
}

fn single(headers: &HeaderMap, name: HeaderName) -> io::Result<Option<&HeaderValue>> {
    let mut values = headers.get_all(name).iter();
    let first = values.next();
    if values.next().is_some() {
        return Err(invalid("ambiguous HTTP response header"));
    }
    Ok(first)
}

fn decimal(value: &str) -> Option<u64> {
    value
        .bytes()
        .all(|b| b.is_ascii_digit())
        .then(|| value.parse().ok())
        .flatten()
}

fn content_range(value: &str) -> Option<(u64, u64, u64)> {
    let (unit, range) = value.split_once(' ')?;
    let (positions, total) = range.split_once('/')?;
    let (start, end) = positions.split_once('-')?;
    if !unit.eq_ignore_ascii_case("bytes") {
        return None;
    }
    Some((decimal(start)?, decimal(end)?, decimal(total)?))
}

// RFC 9110 §8.8.3. An ETag is opaque; obs-text octets are legal.
fn strong_tag(value: &[u8]) -> bool {
    value.len() <= 1024
        && matches!(value, [b'"', inner @ .., b'"']
        if inner.iter().all(|c| matches!(*c, 0x21 | 0x23..=0x7e | 0x80..=0xff)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "standalone test invoked by tests/phase4/tls.py with an ephemeral CA and origin"]
    fn local_tls_range() {
        let url = std::env::var("IA_TEST_ORIGIN").unwrap();
        let pem = std::fs::read(std::env::var_os("IA_TEST_CA").unwrap()).unwrap();
        let ca = reqwest::Certificate::from_pem(&pem).unwrap();
        let client = Client::builder().tls_certs_only([ca]);
        let transport =
            Transport::with_client(client, &url, true, &[], Duration::from_secs(5)).unwrap();
        let mut received = 0;
        let id = transport.probe(&mut received).unwrap();
        assert_eq!(id.len, b"local TLS range fixture".len() as u64);
        let mut buf = [0; 3];
        transport.fetch(&id, 6, &mut buf, &mut received).unwrap();
        assert_eq!(&buf, b"TLS");
        assert_eq!(received, 4);
    }

    #[test]
    fn destination_policy_excludes_special_networks() {
        for ip in [
            "0.0.0.0",
            "127.0.0.1",
            "169.254.3.2",
            "100.64.0.1",
            "198.18.1.2",
            "10.0.0.1",
            "192.0.2.1",
            "224.1.2.3",
            "240.0.0.1",
            "::1",
            "::ffff:10.0.0.1",
            "fc00::",
            "fe80::1",
            "ff02::1",
            "64:ff9b::1",
            "2001:db8::1",
            "2002::1",
            "3fff:234::1",
        ] {
            assert!(!public_address(ip.parse().unwrap()), "{ip}");
        }
        assert!(public_address("1.1.1.1".parse().unwrap()));
        assert!(public_address("2606:4700:4700::1111".parse().unwrap()));
    }

    #[test]
    fn range_numbers_and_entity_tags_are_unambiguous() {
        assert_eq!(content_range("Bytes 0-0/10"), Some((0, 0, 10)));
        for bad in [
            "bytes +0-0/1",
            "bytes */10",
            "bytes 0-1/*",
            "bytes 0-1/18446744073709551616",
        ] {
            assert_eq!(content_range(bad), None);
        }
        assert!(strong_tag(br#""rev2""#));
        assert!(strong_tag(br#""""#));
        for bad in [b"W/\"rev2\"".as_slice(), b"*", b"\"a\",\"b\"", b"\"a b\""] {
            assert!(!strong_tag(bad));
        }
    }
}
