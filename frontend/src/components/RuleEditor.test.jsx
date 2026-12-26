import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import RuleEditor from './RuleEditor.jsx';

const rulesBody = {
  bucket_rules: [{ keyword: 'HİSSE SENEDİ', category: 'equity' }],
  sector_rules: [{ keyword: 'TEKNOLOJİ', category: 'tech' }],
  exclusion_rules: ['OKS'],
};

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status < 400,
    status,
    json: () => Promise.resolve(body),
  });
}

function putBodies() {
  return fetch.mock.calls
    .filter(([, options]) => options?.method === 'PUT')
    .map(([, options]) => JSON.parse(options.body));
}

function resetCalls() {
  return fetch.mock.calls.filter(([, options]) => options?.method === 'DELETE');
}

const resetButton = () => screen.getByRole('button', { name: 'Reset to defaults' });
const saveButton = () => screen.getByRole('button', { name: 'Save & Rebuild' });

describe('RuleEditor', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('does not let a failed load overwrite the saved rules with empty ones', async () => {
    fetch.mockImplementation(() => jsonResponse({ detail: 'Rules file is unreadable.' }, 500));
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Rules file is unreadable.');
    await waitFor(() =>
      expect(screen.queryByText('Loading selection rules…')).not.toBeInTheDocument(),
    );
    expect(saveButton()).toBeDisabled();
    expect(screen.queryByText('No rules in this section yet.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add rule' })).not.toBeInTheDocument();

    // Switching tabs clears the alert; saving must stay blocked.
    await user.click(screen.getByRole('button', { name: /Sectors/ }));
    expect(saveButton()).toBeDisabled();
    await user.click(saveButton());
    expect(putBodies()).toEqual([]);
  });

  it('loads the rules when it is reopened after a failed load', async () => {
    fetch.mockImplementationOnce(() => Promise.reject(new TypeError('Failed to fetch')));
    fetch.mockImplementation(() => jsonResponse(rulesBody));
    const { unmount } = render(<RuleEditor onClose={vi.fn()} onSaved={vi.fn()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch');

    unmount();
    render(<RuleEditor onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByLabelText('bucket_rules keyword 1')).toHaveValue('HİSSE SENEDİ');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(saveButton()).toBeEnabled();
  });

  it('keeps the edits after a failed save and saves them on retry', async () => {
    const onSaved = vi.fn();
    fetch.mockImplementationOnce(() => jsonResponse(rulesBody));
    fetch.mockImplementationOnce(() =>
      jsonResponse({ detail: { code: 'WRITE_FAILED', message: 'Rules could not be saved.' } }, 500),
    );
    fetch.mockImplementation((_url, options) => jsonResponse(JSON.parse(options.body)));
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={onSaved} />);

    const category = await screen.findByLabelText('bucket_rules category 1');
    await user.clear(category);
    await user.type(category, 'stocks');
    await user.click(saveButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Rules could not be saved.');
    expect(onSaved).not.toHaveBeenCalled();
    expect(category).toHaveValue('stocks');

    await waitFor(() => expect(saveButton()).toBeEnabled());
    await user.click(saveButton());

    const edited = {
      ...rulesBody,
      bucket_rules: [{ keyword: 'HİSSE SENEDİ', category: 'stocks' }],
    };
    await waitFor(() => expect(onSaved).toHaveBeenCalledExactlyOnceWith(edited));
    expect(putBodies()).toEqual([edited, edited]);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('resets to the defaults only after a confirmation', async () => {
    const defaults = { ...rulesBody, exclusion_rules: ['OKS', 'KAPALI'] };
    const onSaved = vi.fn();
    fetch.mockImplementation((_url, options) =>
      jsonResponse(options?.method === 'DELETE' ? defaults : rulesBody),
    );
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={onSaved} />);
    expect(resetButton()).toBeDisabled();
    const keyword = await screen.findByLabelText('bucket_rules keyword 1');
    await user.type(keyword, ' X');

    await user.click(resetButton());
    expect(screen.getByText(/permanently discards all your rule edits/)).toBeInTheDocument();
    const keep = screen.getByRole('button', { name: 'Keep my rules' });
    expect(keep).toHaveFocus();
    await user.click(keep);
    expect(resetButton()).toHaveFocus();
    expect(resetCalls()).toHaveLength(0);
    expect(keyword).toHaveValue('HİSSE SENEDİ X');

    await user.click(resetButton());
    await user.click(screen.getByRole('button', { name: 'Reset & Rebuild' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledExactlyOnceWith(defaults));
    expect(resetCalls()).toEqual([['/api/selection-rules', expect.anything()]]);
    expect(putBodies()).toEqual([]);
  });

  it('recovers from a damaged rules file with a reset but never with a save', async () => {
    const message = 'Your saved selection rules are damaged.';
    const onSaved = vi.fn();
    fetch.mockImplementation((_url, options) =>
      options?.method === 'DELETE'
        ? jsonResponse(rulesBody)
        : jsonResponse({ detail: { code: 'USER_RULES_INVALID', message } }, 503),
    );
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={onSaved} />);

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(await screen.findByText(/or use Reset to defaults below/)).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();

    await user.click(resetButton());
    await user.click(screen.getByRole('button', { name: 'Reset & Rebuild' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledExactlyOnceWith(rulesBody));
  });

  it('does not offer a reset when the rules failed to load for another reason', async () => {
    fetch.mockImplementation(() =>
      jsonResponse({ detail: { code: 'RULES_UNAVAILABLE', message: 'Try later.' } }, 503),
    );
    render(<RuleEditor onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Try later.');
    expect(resetButton()).toBeDisabled();
  });

  it('keeps the edits and offers a reset when the file was damaged after the load', async () => {
    fetch.mockImplementation((_url, options) =>
      options?.method === 'PUT'
        ? jsonResponse({ detail: { code: 'USER_RULES_INVALID', message: 'Damaged.' } }, 503)
        : jsonResponse(rulesBody),
    );
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={vi.fn()} />);
    await user.type(await screen.findByLabelText('bucket_rules keyword 1'), ' X');

    await user.click(saveButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Damaged.');
    expect(screen.getByLabelText('bucket_rules keyword 1')).toHaveValue('HİSSE SENEDİ X');
    expect(resetButton()).toBeEnabled();
  });

  it('keeps the editor open with the edits when the reset fails', async () => {
    const onSaved = vi.fn();
    fetch.mockImplementation((_url, options) =>
      options?.method === 'DELETE'
        ? jsonResponse({ detail: { code: 'RULES_RESET_FAILED', message: 'Not reset.' } }, 500)
        : jsonResponse(rulesBody),
    );
    const user = userEvent.setup();
    render(<RuleEditor onClose={vi.fn()} onSaved={onSaved} />);
    await user.type(await screen.findByLabelText('bucket_rules keyword 1'), ' X');

    await user.click(resetButton());
    await user.click(screen.getByRole('button', { name: 'Reset & Rebuild' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Not reset.');
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByLabelText('bucket_rules keyword 1')).toHaveValue('HİSSE SENEDİ X');
    expect(saveButton()).toBeEnabled();
  });
});
