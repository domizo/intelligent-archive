//! Charge actual stdout bytes, including control frames, errors and JSON-RPC IDs.
use std::io;
use std::pin::Pin;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};
use std::task::{Context, Poll};
use tokio::io::AsyncWrite;
use tokio::sync::Notify;

pub(crate) struct BoundedOutput<W> {
    writer: W,
    remaining: Arc<AtomicUsize>,
    exhausted: Arc<Notify>,
}

impl<W> BoundedOutput<W> {
    pub fn new(writer: W, remaining: Arc<AtomicUsize>, exhausted: Arc<Notify>) -> Self {
        Self {
            writer,
            remaining,
            exhausted,
        }
    }
}

impl<W: AsyncWrite + Unpin> AsyncWrite for BoundedOutput<W> {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<io::Result<usize>> {
        // rmcp serializes one whole message before sending it through its single
        // framed writer. Refuse the message before writing an incomplete frame.
        if buf.len() > self.remaining.load(Relaxed) {
            self.exhausted.notify_one();
            return Poll::Ready(Err(io::Error::other("MCP session output exhausted")));
        }
        let result = Pin::new(&mut self.writer).poll_write(cx, buf);
        if let Poll::Ready(Ok(count)) = result {
            self.remaining.fetch_sub(count, Relaxed);
        }
        result
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.writer).poll_flush(cx)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.writer).poll_shutdown(cx)
    }
}
