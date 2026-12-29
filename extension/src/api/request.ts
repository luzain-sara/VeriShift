// Plain HTTP helper. It does not import 'vscode', so it can be tested with Node alone.

export type ApiErrorKind =
    | 'invalid-url'       // the configured address is not an http(s) URL
    | 'offline'           // no connection could be made
    | 'timeout'           // connected or connecting, but no complete answer in time
    | 'http'              // the server answered with an error status
    | 'invalid-response'; // the server answered, but not with what we expect

export class ApiError extends Error {
    constructor(
        readonly kind: ApiErrorKind,
        message: string,
        readonly status?: number,
        /** The backend's error code, when it gave one. */
        readonly code?: string,
        /** Its whole "detail" object, which can say more than the message. */
        readonly detail?: Record<string, unknown>
    ) {
        super(message);
        this.name = 'ApiError';
    }
}

/** Text that is safe to show to the user for any thrown value. */
export function errorMessage(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

/** A few words that fit in the narrow sidebar; errorMessage has the details. */
export function errorTitle(error: unknown): string {
    if (error instanceof ApiError) {
        switch (error.kind) {
            case 'invalid-url': return 'Invalid backend address';
            case 'offline': return 'Backend not reachable';
            case 'timeout': return 'Backend not responding';
            case 'http': return error.status === 401
                ? 'Access token needed'
                : `Backend error ${error.status}`;
            case 'invalid-response': return 'Unexpected backend response';
        }
    }
    return 'Unable to load';
}

export interface RequestOptions {
    /** When given, the request is a POST with this JSON body. */
    body?: unknown;
    /** Sent as a bearer token. */
    token?: string;
}

export async function requestJson(
    baseUrl: string,
    path: string,
    timeoutMs: number,
    options: RequestOptions = {}
): Promise<unknown> {
    if (!isHttpUrl(baseUrl)) {
        throw new ApiError(
            'invalid-url',
            `"${baseUrl}" is not a valid backend address. ` +
            'Check the verishift.apiBaseUrl setting.'
        );
    }

    const headers: Record<string, string> = {};
    if (options.token) {
        headers.authorization = `Bearer ${options.token}`;
    }
    const init: RequestInit = { headers };
    if (options.body !== undefined) {
        headers['content-type'] = 'application/json';
        init.method = 'POST';
        init.body = JSON.stringify(options.body);
    }

    // The signal covers the whole exchange, including reading the body.
    const signal = AbortSignal.timeout(timeoutMs);

    let response: Response;
    try {
        response = await fetch(`${baseUrl}${path}`, { ...init, signal });
    } catch (error) {
        throw connectionError(error, signal, baseUrl, timeoutMs, init.method);
    }

    let text: string;
    try {
        text = await response.text();
    } catch (error) {
        throw connectionError(error, signal, baseUrl, timeoutMs, init.method);
    }

    if (response.status === 401) {
        throw new ApiError(
            'http',
            'The backend needs a valid access token. ' +
            'Run "VeriShift: Set Access Token" from the Command Palette.',
            401
        );
    }
    if (!response.ok) {
        const detail = errorDetail(text) || response.statusText;
        throw new ApiError(
            'http',
            `The backend returned ${response.status}` +
            (detail ? `: ${detail}` : ''),
            response.status,
            errorCode(text),
            errorObject(text)
        );
    }

    try {
        return JSON.parse(text);
    } catch {
        throw new ApiError(
            'invalid-response',
            `${baseUrl} did not return JSON. Is it the VeriShift backend?`
        );
    }
}

function isHttpUrl(value: string): boolean {
    try {
        return ['http:', 'https:'].includes(new URL(value).protocol);
    } catch {
        return false;
    }
}

function connectionError(
    error: unknown,
    signal: AbortSignal,
    baseUrl: string,
    timeoutMs: number,
    method: string | undefined
): ApiError {
    if (signal.aborted) {
        return new ApiError(
            'timeout',
            `No answer from ${baseUrl} within ${timeoutMs / 1000} seconds.` +
            // Sending again could do the same thing twice.
            (method === 'POST'
                ? ' The request may still have been processed: ' +
                  'refresh the runs before you try again.'
                : '')
        );
    }

    // fetch reports only "fetch failed"; the real reason is in `cause`.
    const cause = (error as { cause?: { code?: string; message?: string } })
        ?.cause;
    const reason = cause?.code || cause?.message || errorMessage(error);

    return new ApiError(
        'offline',
        `Cannot reach the backend at ${baseUrl} (${reason}). Is it running?`
    );
}

function errorObject(text: string): Record<string, unknown> | undefined {
    try {
        const detail = (JSON.parse(text) as { detail?: unknown })?.detail;
        return detail && typeof detail === 'object' && !Array.isArray(detail)
            ? detail as Record<string, unknown> : undefined;
    } catch {
        return undefined;
    }
}

function errorCode(text: string): string | undefined {
    try {
        const code = (JSON.parse(text) as { detail?: { code?: unknown } })
            ?.detail?.code;
        return typeof code === 'string' ? code : undefined;
    } catch {
        return undefined;
    }
}

/**
 * FastAPI errors look like {"detail": ...}, where detail is a string, a list of
 * {loc, msg} validation errors, or (v2 backend) an object with a message.
 */
function errorDetail(text: string): string {
    let detail: unknown;
    try {
        detail = (JSON.parse(text) as { detail?: unknown } | null)?.detail;
    } catch {
        return '';
    }

    if (typeof detail === 'string') {
        return detail;
    }
    if (Array.isArray(detail)) {
        return detail
            .map((item) => (item as { msg?: unknown } | null)?.msg)
            .filter((msg) => typeof msg === 'string')
            .join('; ');
    }

    const { message, issues } =
        (detail ?? {}) as { message?: unknown; issues?: unknown };
    if (typeof message !== 'string') {
        return '';
    }
    // A rejected import lists which file is wrong, and why.
    const reasons = (Array.isArray(issues) ? issues : [])
        .slice(0, 5)
        .map((issue: { path?: unknown; reason?: unknown; message?: unknown }) =>
            [issue?.path, issue?.reason ?? issue?.message]
                .filter((part) => typeof part === 'string')
                .join(': '))
        .filter(Boolean);
    return reasons.length ? `${message} (${reasons.join('; ')})` : message;
}
