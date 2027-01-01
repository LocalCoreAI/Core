//! A model file that Core runs itself with llama.cpp.
use crate::app::{CoreApp, Message};
use iced::Task;
use serde::Deserialize;
use std::{path::PathBuf, time::Duration};

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct ModelFile {
    /// Core uses the file now, not another server.
    pub active: bool,
    pub model: String,
    pub size: u64,
    pub images: bool,
    pub program: String,
    pub downloading: bool,
    pub done: u64,
    pub detail: String,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Part {
    Model,
    Program,
}

#[derive(Debug, Clone)]
pub enum Step {
    Look,
    Choose(Part),
    Chosen(Part, Option<PathBuf>),
    Use,
    Get,
    Came(Box<Result<ModelFile, String>>),
}

impl ModelFile {
    pub fn name(&self) -> &str {
        self.model.rsplit(['\\', '/']).next().unwrap_or_default()
    }

    /// One line under "Model file".
    pub fn about(&self) -> String {
        if self.model.is_empty() {
            return "Core can run a GGUF model file itself, with llama.cpp. No other program is needed.".into();
        }
        if self.size == 0 {
            return format!("{} is no longer there.", self.name());
        }
        let size = self.size as f64 / 1e9;
        let eyes = if self.images { " · reads images" } else { "" };
        format!("{} · {size:.1} GB{eyes}", self.name())
    }

    /// The file is chosen, but llama.cpp is not on this PC yet.
    pub fn needs_program(&self) -> bool {
        !self.model.is_empty() && self.program.is_empty()
    }

    pub fn progress(&self) -> String {
        format!("Downloading… {} MB", self.done / 1_000_000)
    }
}

impl CoreApp {
    pub fn runs_file(&self) -> bool {
        self.model_file.as_ref().is_some_and(|file| file.active)
    }

    pub fn file_step(&mut self, step: Step) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let ask = |request| {
            Task::perform(async move { bridge.model_file(request).await.map_err(|e| e.to_string()) }, |r| {
                Message::ModelFile(Step::Came(Box::new(r)))
            })
        };
        match step {
            Step::Look => ask(None),
            Step::Get => ask(Some(serde_json::Value::Null)),
            Step::Choose(part) if self.settings_editable() => {
                self.saving = true;
                Task::perform(
                    async move {
                        tokio::task::spawn_blocking(move || {
                            crate::chrome::choose_file(match part {
                                Part::Model => crate::chrome::MODELS,
                                Part::Program => crate::chrome::LLAMA,
                            })
                        })
                        .await
                        .ok()
                        .flatten()
                    },
                    move |path| Message::ModelFile(Step::Chosen(part, path)),
                )
            }
            Step::Chosen(_, None) => {
                self.saving = false;
                Task::none()
            }
            Step::Chosen(part, Some(path)) => {
                self.saving = true;
                let field = if part == Part::Model { "model" } else { "program" };
                ask(Some(serde_json::json!({ field: path.to_string_lossy() })))
            }
            Step::Use if self.settings_editable() => {
                self.saving = true;
                ask(Some(serde_json::json!({})))
            }
            Step::Came(result) => {
                match *result {
                    Err(error) => {
                        self.saving = false;
                        self.error = Some(error);
                    }
                    Ok(file) => {
                        let old = self.model_file.replace(file.clone()).unwrap_or_default();
                        if file.downloading {
                            return Task::perform(tokio::time::sleep(Duration::from_millis(700)), |()| Message::ModelFile(Step::Look));
                        }
                        if !file.detail.is_empty() && old.downloading {
                            self.error = Some(file.detail.clone());
                        }
                        let asked = std::mem::take(&mut self.saving);
                        if old.downloading && !file.program.is_empty() && !file.model.is_empty() && self.settings_editable() {
                            return self.file_step(Step::Use);
                        }
                        if asked && file.active {
                            self.endpoint_edit = None;
                            self.engine_state = "loading".into();
                            return self.connect();
                        }
                    }
                }
                Task::none()
            }
            _ => Task::none(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_model_file_is_described_in_plain_words() {
        let mut file = ModelFile::default();
        assert!(file.about().contains("GGUF") && !file.needs_program());
        file.model = r"D:\Models\Demo-Q4_K_M.gguf".into();
        assert_eq!(file.about(), "Demo-Q4_K_M.gguf is no longer there.");
        file.size = 21_166_323_776;
        file.images = true;
        assert_eq!(file.about(), "Demo-Q4_K_M.gguf · 21.2 GB · reads images");
        assert!(file.needs_program());
    }
}
