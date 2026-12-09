//! Rank English text against Vision's generated labels in text space.

use aiarc_core::{Error, Result};
use aiarc_intelligence::vector::{LocalModel, ModelInfo};
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

pub(crate) const MAX_QUERY_BYTES: usize = 512;
const MAX_LABELS: usize = 8;
const MAX_LABEL_BYTES: usize = 255;
const MIN_COSINE: f32 = 0.35;

#[derive(Clone, Debug)]
pub(crate) struct Label {
    pub(crate) text: String,
    pub(crate) confidence: f32,
}

#[derive(Clone, Copy, Debug)]
pub(crate) enum Mode {
    Lexical,
    Hybrid,
}

type Terms = BTreeSet<String>;
type Vector = Rc<[f32]>;

pub(crate) struct Ranker {
    model: Option<LocalModel>,
    embeddings: BTreeMap<String, Option<Vector>>,
}

pub(crate) struct PreparedLabel {
    label: Label,
    terms: Terms,
    vector: Option<Vector>,
}

pub(crate) struct PreparedQuery {
    terms: Terms,
    vector: Option<Vec<f32>>,
    route: &'static str,
}

pub(crate) struct ScoredLabel<'a> {
    pub(crate) label: &'a str,
    pub(crate) confidence: f32,
    pub(crate) lexical: f32,
    pub(crate) cosine: Option<f32>,
    pub(crate) score: f32,
}

pub(crate) fn validate_query(text: &str) -> Result<()> {
    if text.len() > MAX_QUERY_BYTES {
        return Err(Error::Limit("image text query bytes"));
    }
    if text.contains('\0') || text.trim().is_empty() {
        return Err(Error::Policy("invalid image text query"));
    }
    Ok(())
}

impl Ranker {
    pub(crate) fn new(mode: Mode) -> Result<Self> {
        let model = match mode {
            Mode::Lexical => None,
            Mode::Hybrid => Some(LocalModel::open("apple-word-en")?),
        };
        Ok(Self {
            model,
            embeddings: BTreeMap::new(),
        })
    }

    pub(crate) fn model_info(&self) -> Option<&ModelInfo> {
        self.model.as_ref().map(LocalModel::info)
    }

    pub(crate) fn prepare(&mut self, labels: Vec<Label>) -> Result<Vec<PreparedLabel>> {
        if labels.len() > MAX_LABELS {
            return Err(Error::Limit("image classification label count"));
        }
        let mut prepared = Vec::with_capacity(labels.len());
        for label in labels {
            if label.text.len() > MAX_LABEL_BYTES
                || label.text.trim().is_empty()
                || label.text.chars().any(char::is_control)
                || !(0.0..=1.0).contains(&label.confidence)
            {
                return Err(Error::Invalid("image classification label"));
            }
            let terms = terms(&label.text);
            let mut vector = None;
            if let Some(model) = &self.model
                && !terms.is_empty()
                && label.confidence > 0.0
            {
                let text = embedding_text(&terms);
                if let Some(cached) = self.embeddings.get(&text) {
                    vector = cached.clone();
                } else {
                    vector = model.embed(&text)?.map(Rc::from);
                    self.embeddings.insert(text, vector.clone());
                }
            }
            prepared.push(PreparedLabel {
                label,
                terms,
                vector,
            });
        }
        Ok(prepared)
    }

    pub(crate) fn query(&self, text: &str) -> Result<PreparedQuery> {
        validate_query(text)?;
        let terms = terms(text);
        let vector = match &self.model {
            Some(model) if !terms.is_empty() => model.embed(&embedding_text(&terms))?,
            _ => None,
        };
        let route = match (&self.model, &vector) {
            (None, _) => "lexical",
            (Some(_), None) => "lexical_no_embedding",
            (Some(_), Some(_)) => "hybrid",
        };
        Ok(PreparedQuery {
            terms,
            vector,
            route,
        })
    }
}

impl PreparedQuery {
    pub(crate) fn route(&self) -> &'static str {
        self.route
    }

    pub(crate) fn score<'a>(&self, labels: &'a [PreparedLabel]) -> Option<ScoredLabel<'a>> {
        if self.terms.is_empty() {
            return None;
        }
        labels
            .iter()
            .filter_map(|label| self.score_label(label))
            .max_by(|a, b| {
                a.score
                    .total_cmp(&b.score)
                    .then_with(|| b.label.cmp(a.label))
            })
    }

    fn score_label<'a>(&self, label: &'a PreparedLabel) -> Option<ScoredLabel<'a>> {
        let lexical =
            self.terms.intersection(&label.terms).count() as f32 / self.terms.len() as f32;
        let cosine = self
            .vector
            .as_deref()
            .zip(label.vector.as_deref())
            .filter(|(a, b)| a.len() == b.len())
            .map(|(a, b)| a.iter().zip(b).map(|(x, y)| x * y).sum::<f32>())
            .filter(|value| value.is_finite())
            .map(|value| value.clamp(-1.0, 1.0));
        let similarity = if self.vector.is_some() {
            let semantic = cosine.filter(|value| *value >= MIN_COSINE).unwrap_or(0.0);
            0.7 * lexical + 0.3 * semantic
        } else {
            lexical
        };
        let confidence = label.label.confidence;
        let score = (confidence * similarity).clamp(0.0, 1.0);
        (score > 0.0).then_some(ScoredLabel {
            label: &label.label.text,
            confidence,
            lexical,
            cosine,
            score,
        })
    }
}

fn terms(text: &str) -> Terms {
    const STOPWORDS: &[&str] = &[
        "a", "an", "and", "at", "by", "find", "for", "image", "in", "me", "of", "on", "or",
        "photo", "picture", "please", "show", "the", "to", "with",
    ];
    text.split(|character: char| !character.is_ascii_alphanumeric())
        .filter(|word| !word.is_empty())
        .map(str::to_ascii_lowercase)
        .filter(|word| !STOPWORDS.contains(&word.as_str()))
        .collect()
}

fn embedding_text(terms: &Terms) -> String {
    terms
        .iter()
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lexical_counts_distinct_words_and_breaks_ties_by_label() {
        let mut ranker = Ranker::new(Mode::Lexical).unwrap();
        let labels = ranker
            .prepare(vec![
                Label {
                    text: "woodland".into(),
                    confidence: 1.0,
                },
                Label {
                    text: "oak_tree".into(),
                    confidence: 0.5,
                },
                Label {
                    text: "birch tree".into(),
                    confidence: 0.5,
                },
            ])
            .unwrap();
        let query = ranker.query("Show me a broad TREE; tree").unwrap();
        let hit = query.score(&labels).unwrap();
        assert_eq!(hit.label, "birch tree");
        assert_eq!(hit.lexical, 0.5);
        assert_eq!(hit.score, 0.25);
        assert!(
            ranker
                .query("please show me a photo")
                .unwrap()
                .score(&labels)
                .is_none()
        );
    }

    #[test]
    fn hybrid_rejects_weak_semantic_only_matches_but_retains_lexical_matches() {
        let query = PreparedQuery {
            terms: terms("ship"),
            vector: Some(vec![1.0, 0.0]),
            route: "hybrid",
        };
        let mut label = PreparedLabel {
            label: Label {
                text: "boat".into(),
                confidence: 0.8,
            },
            terms: terms("boat"),
            vector: Some(vec![0.1, 1.0].into()),
        };
        assert!(query.score(std::slice::from_ref(&label)).is_none());
        label.vector = Some(vec![0.8, 0.6].into());
        let hit = query.score(std::slice::from_ref(&label)).unwrap();
        assert_eq!(hit.lexical, 0.0);
        assert_eq!(hit.cosine, Some(0.8));
        assert!((hit.score - 0.192).abs() < 0.0001);
        label.terms = terms("ship");
        label.vector = Some(vec![-1.0, 0.0].into());
        let hit = query.score(std::slice::from_ref(&label)).unwrap();
        assert_eq!(hit.cosine, Some(-1.0));
        assert!((hit.score - 0.56).abs() < 0.0001);
    }
}
