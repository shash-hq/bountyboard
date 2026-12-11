"""Which account does a typed "username or email" mean?"""
from django.contrib.auth import get_user_model


def account_for_identifier(identifier):
    """The account, or None. Input with an "@" is read as an email first, then as a username: nothing
    stops a username from being someone's email address, and its owner must still be able to log in.

    Usernames match in any case (the database keeps them unique that way, so at most one account
    does), as emails always have. Both queries always run, so a known and an unknown identifier
    cost the same.
    """
    users = get_user_model().objects
    by_username = users.filter(username__iexact=identifier).first()
    by_email = users.filter(email__iexact=identifier).first()
    first, second = (by_email, by_username) if "@" in identifier else (by_username, by_email)
    return first or second
