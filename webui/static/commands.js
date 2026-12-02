(() => {
  const key = 'curalit-job-history';
  const status = document.getElementById('command-history-status');
  let history;
  try {
    history = JSON.parse(localStorage.getItem(key) || '[]');
    if (!Array.isArray(history)) throw new Error('Invalid command history');
    const { jobId, jobTitle, jobScope } = document.body.dataset;
    if (jobId && jobTitle && jobScope) {
      history = [{ id: jobId, title: jobTitle, scope: jobScope }, ...history.filter(job => job.id !== jobId)].slice(0, 50);
      localStorage.setItem(key, JSON.stringify(history));
    }
  } catch (error) {
    if (status) status.textContent = 'Could not access this browser’s command history.';
    return;
  }

  const container = document.getElementById('command-history');
  if (!container) return;
  const jobs = history.filter(job => job && job.scope === document.body.dataset.commandScope && typeof job.id === 'string');
  if (!jobs.length) {
    status.textContent = 'No jobs from this page have been opened in this browser yet.';
    return;
  }
  status.textContent = '';
  for (const job of jobs) {
    const section = document.createElement('section');
    section.className = 'card';
    const heading = document.createElement('h2');
    heading.textContent = `${job.title} (${job.id})`;
    const message = document.createElement('p');
    message.textContent = 'Loading…';
    section.append(heading, message);
    container.append(section);
    fetch(`/api/job/${encodeURIComponent(job.id)}/commands`, { cache: 'no-store' })
      .then(response => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.json();
      })
      .then(data => {
        if (!data.done) {
          message.textContent = 'This job is still running. Reload this page when it finishes.';
          return;
        }
        message.textContent = data.succeeded ? 'Completed steps:' : 'Job failed; only attempted steps are shown:';
        if (!data.script) {
          message.textContent += ' No commands were recorded.';
          return;
        }
        function addCommands(label, value, buttonLabel) {
          const heading = document.createElement('h3');
          heading.textContent = label;
          const script = document.createElement('textarea');
          script.className = 'command-script';
          script.readOnly = true;
          script.setAttribute('aria-label', `${label} for ${job.title}`);
          script.value = value;
          const copy = document.createElement('button');
          copy.type = 'button';
          copy.textContent = buttonLabel;
          const feedback = document.createElement('p');
          feedback.setAttribute('role', 'status');
          copy.addEventListener('click', async () => {
            try {
              if (!navigator.clipboard) throw new Error('Clipboard unavailable');
              await navigator.clipboard.writeText(script.value);
              feedback.textContent = 'Commands copied.';
            } catch (error) {
              script.focus();
              script.select();
              feedback.textContent = 'Clipboard unavailable. The commands are selected; copy them manually.';
            }
          });
          section.append(heading, script, copy, feedback);
        }
        addCommands('Original execution commands', data.script, 'Copy commands');
        if (data.native_script) {
          addCommands('Native-server commands', data.native_script, 'Copy native commands');
        }
      })
      .catch(error => {
        message.textContent = `Unable to load this job’s commands (${error.message}).`;
      });
  }
})();
