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
});
