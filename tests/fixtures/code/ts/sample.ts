export interface User {
  id: string;
  name: string;
}

export class UserService {
  private users: Map<string, User> = new Map();

  getUser(id: string): User | undefined {
    return this.users.get(id);
  }

  createUser(name: string): User {
    const user = { id: crypto.randomUUID(), name };
    this.users.set(user.id, user);
    return user;
  }
}

export function validateEmail(email: string): boolean {
  return email.includes('@');
}

type UserId = string;
