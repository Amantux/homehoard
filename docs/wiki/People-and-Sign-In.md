# People and sign-in

The people who share an inventory are a **household**. An **owner** can also manage people, API keys and the
vault passphrase. A **member** can do all the rest.

## Add a person

**Home Assistant add-on:** you do nothing. A person who opens HomeHoard from the Home Assistant sidebar becomes
a member of your household.

**Docker:**

1. Open **Household**. Under **Invite someone**, create an invitation code and copy it. HomeHoard shows it
   only once.
2. Send the code to the person, with the address of HomeHoard.
3. They select **Need an account? Register** and enter the code in **Invitation code**.

## Change a role or remove a person

Open **Household**. Select **Make owner**, **Remove owner status** or **Remove** next to the name. If you have
a second owner, the household can go on without you.

## Forgotten passwords

HomeHoard sends no email, so a person must help.

- **A member:** an owner opens **Household**, selects **Reset password** and gives the member the temporary
  password.
- **An owner, with Docker:** another owner cannot do this. Run this on the server. Replace the email.

  ```bash
  docker compose exec -w /app/backend homehoard python3 -m app.reset_password you@example.com
  ```

- **The add-on:** open HomeHoard from the Home Assistant sidebar. You do not need a password there. If you turned
  sign-in on and use the port directly, see
  [the command for the add-on](../../homehoard/DOCS.md#if-an-owner-forgets-the-password).

The person signs in with the temporary password and must then choose a new one.

## API keys

Other programs use an API key and not your password. Open **Home Assistant** in the sidebar.

| Scope | For |
|---|---|
| Full | the Home Assistant integration |
| REST only | your own scripts |
| MCP only | an AI program |
| Debug only | reading logs to find a problem |

Set **Access** to **Read only** if the program must not change anything. If a key leaks, select **Revoke**.

## Sign out

On a shared computer, always sign out. This ends your sessions on all devices.
