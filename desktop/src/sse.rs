use crate::domain::Event;

const FRAME_LIMIT: usize = 16 * 1024 * 1024;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("The service returned a stream event larger than the desktop client supports.")]
    TooLarge,
    #[error("The service returned an invalid generation event.")]
    Invalid(#[source] serde_json::Error),
}

#[derive(Default)]
pub struct Decoder {
    line: Vec<u8>,
    body: Vec<u8>,
}

impl Decoder {
    pub fn push(&mut self, chunk: &[u8]) -> Result<Vec<Event>, Error> {
        let mut events = Vec::new();
        for part in chunk.split_inclusive(|byte| *byte == b'\n') {
            if self.line.len() + self.body.len() + part.len() > FRAME_LIMIT {
                return Err(Error::TooLarge);
            }
            self.line.extend_from_slice(part);
            if part.last() != Some(&b'\n') {
                continue;
            }
            let raw = &self.line[..self.line.len() - 1];
            let line = raw.strip_suffix(b"\r").unwrap_or(raw);
            if line.is_empty() && !self.body.is_empty() {
                events.push(serde_json::from_slice(&self.body).map_err(Error::Invalid)?);
                self.body.clear();
            } else if let Some(value) = line.strip_prefix(b"data:") {
                if !self.body.is_empty() {
                    self.body.push(b'\n');
                }
                self.body
                    .extend_from_slice(value.strip_prefix(b" ").unwrap_or(value));
            }
            self.line.clear();
        }
        Ok(events)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_split_utf8_crlf_and_independent_channels() {
        let wire = concat!(
            ": keep-alive\r\n\r\n",
            "data: {\"type\":\"reasoning_delta\",\r\n",
            "data: \"generation_id\":\"00000000-0000-0000-0000-000000000000\",\"text\":\"π\"}\r\n\r\n",
            "data: {\"type\":\"answer_delta\",\"generation_id\":\"00000000-0000-0000-0000-000000000000\",\"text\":\"answer\"}\n\n",
        );
        for split in 0..=wire.len() {
            let mut decoder = Decoder::default();
            let mut events = decoder.push(&wire.as_bytes()[..split]).unwrap();
            events.extend(decoder.push(&wire.as_bytes()[split..]).unwrap());
            assert_eq!(events.len(), 2);
            assert!(matches!(&events[0], Event::ReasoningDelta { text, .. } if text == "π"));
            assert!(matches!(&events[1], Event::AnswerDelta { text, .. } if text == "answer"));
        }
    }

    #[test]
    fn bounds_invalid_and_unfinished_events() {
        let mut decoder = Decoder::default();
        assert!(
            decoder
                .push(b"data: {\"type\":\"unknown\"}")
                .unwrap()
                .is_empty()
        );
        assert!(matches!(decoder.push(b"\n\n"), Err(Error::Invalid(_))));
        assert!(matches!(
            Decoder::default().push(&vec![b'a'; FRAME_LIMIT + 1]),
            Err(Error::TooLarge)
        ));
    }
}
