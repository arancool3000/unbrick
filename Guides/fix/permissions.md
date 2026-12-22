# Access denied or permission errors

keywords: access denied permission denied can't open folder you need permission locked file read only
os: Both
tool: fileopen, explain

## Symptoms
- 'Access denied'
- 'You don't have permission'

## Quick checks
- Are you signed in as the account that owns the files?

## Fixes (safest first)
1. Only change permissions on your own files, never on the Windows, Program Files or System folders.
2. Windows: right-click folder > Properties > Security > Edit to add your account; or Advanced > Owner > Change.
3. Mac: select the folder > File > Get Info > Sharing & Permissions, click the lock, add yourself.
4. Windows: Controlled folder access may block apps: Windows Security > Virus & threat protection > Manage ransomware protection.
5. Mac: System Settings > Privacy & Security > Files and Folders / Full Disk Access for the app.

## Unbrick tool
- More tools > Files that won't open
- More tools > Explain what went wrong

## When to stop and get a pro
- Files renamed with odd extensions and a ransom note: ransomware; disconnect and get help.
- Always back up important files before bigger fixes.
