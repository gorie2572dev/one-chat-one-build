# Git commands denied by workspace hooks

The pre-tool hook blocks these operations so they do not turn into repeated approval prompts. Use safe inspection commands such as `git status`, `git diff`, and `git log` instead.

1. `git push` (all remotes and refspecs)
2. `git push --force`
3. `git push --force-with-lease`
4. `git push -f`
5. `git push --no-verify`
6. `git commit --no-verify`
7. `git reset --hard`
8. `git clean -f` and every forced `git clean` variant
9. `git checkout -f` / `git checkout --force`
10. `git checkout -- <path>` (discard path changes)
11. `git restore --source ...`
12. `git restore --worktree ...`
13. `git branch -d ...`
14. `git branch -D ...`
15. `git branch --delete ...`
16. `git tag -d ...` / `git tag --delete ...`
17. `git stash drop ...`
18. `git stash clear`
19. `git reflog delete ...`
20. `git reflog expire ...`
21. `git filter-branch ...`
22. `git filter-repo ...`
23. `git rebase --root ...`
24. `git rebase --onto ...`
25. `git rebase -i ...` / `git rebase --interactive ...`
26. `git commit --amend ...`
27. `git merge --abort`
28. `git worktree remove ...`
29. `git worktree prune`
30. `git remote remove ...` / `git remote rm ...`
31. `git update-ref -d ...`
32. `git gc --prune=now ...`
33. `git config --unset ...` / `git config --remove-section ...`
34. `git notes remove ...`
35. `git replace -d ...`

The pre-tool hook checks the whole shell command for these patterns, including commands chained with `;`, `&&`, or `||`.
