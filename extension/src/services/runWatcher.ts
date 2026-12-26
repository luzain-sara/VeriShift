import { ApiError } from '../api/request';
import { RunProgress, RunStatus } from '../models/run';

/** True while the backend will change the run by itself (same as Studio). */
export function isActive(run: RunProgress): boolean {
    return run.status === 'running' ||
        (run.status === 'pending' && run.progress?.stage === 'queued');
}

const MAX_FAILURES = 3;

export interface WatchOptions {
    getProgress(): Promise<RunProgress>;
    onProgress(progress: RunProgress): void;
    isCancelled(): boolean;
    wait(): Promise<void>;
}

/**
 * Polls until the run stops changing. Returns the final status, or undefined
 * when the user stopped watching. Short connection problems are tolerated.
 */
export async function watchRun(
    options: WatchOptions
): Promise<RunStatus | undefined> {
    let failures = 0;

    while (!options.isCancelled()) {
        try {
            const progress = await options.getProgress();
            failures = 0;
            if (!isActive(progress)) {
                return progress.status;
            }
            options.onProgress(progress);
        } catch (error) {
            failures += 1;
            const temporary = error instanceof ApiError &&
                (error.kind === 'offline' || error.kind === 'timeout');
            if (!temporary || failures >= MAX_FAILURES) {
                throw error;
            }
        }
        await options.wait();
    }
    return undefined;
}
