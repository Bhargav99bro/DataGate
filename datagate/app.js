const feedback = document.querySelector('#feedback');
const buttons = [...document.querySelectorAll('button')];

async function submit(path, file) {
  buttons.forEach(button => { button.disabled = true; });
  feedback.textContent = 'Checking batch…';
  try {
    const headers = {'X-DataGate': '1'};
    if (file) headers['X-Filename'] = encodeURIComponent(file.name.slice(0, 120));
    const response = await fetch(path, {method: 'POST', headers, body: file});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Could not run the batch.');
    // Re-read the warehouse and audit tables from the server, not from client state.
    const page = new URL(location.href);
    page.searchParams.set('run', result.run_id);
    page.hash = 'run-' + result.run_id;
    location.assign(page);
  } catch (error) {
    feedback.textContent = error.message;
    buttons.forEach(button => { button.disabled = false; });
  }
}
document.querySelectorAll('[data-sample]').forEach(button => {
  button.addEventListener('click', () => submit('/sample/' + button.dataset.sample));
});
document.querySelector('#upload').addEventListener('submit', event => {
  event.preventDefault();
  const file = document.querySelector('#csv').files[0];
  if (file) submit('/ingest', file);
});
