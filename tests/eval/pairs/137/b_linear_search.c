int linear_search(int a[], int n, int key)
{
  int i;
  for (i = 0; n > i; i++)
  {
    if (key == a[i])
      return i;
  }

  return -1;
}


